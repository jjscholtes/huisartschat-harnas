"""Client voor lokale modellen in LM Studio (OpenAI-compatibele API).

Weigert elke server die niet op deze computer draait: patiëntgegevens
mogen het apparaat niet verlaten.
"""

import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_URL = os.environ.get("HARNAS_BASE_URL", "http://127.0.0.1:1234/v1")
MODEL = os.environ.get("HARNAS_MODEL", "medgemma-2-26b-a4b-it")
# denken (MedGemma: aan/uit): 'none' = uit (3-5x sneller), '' = aan (standaard van het model)
DENKEN = os.environ.get("HARNAS_DENKEN", "none")
LOKALE_HOSTS = {"127.0.0.1", "localhost", "::1"}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError("Redirects zijn niet toegestaan voor lokale LLM-verzoeken")


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _url(pad):
    url = BASE_URL.rstrip("/") + pad
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise RuntimeError(f"Geweigerd: protocol '{parsed.scheme}' is niet toegestaan (gebruik http/https).")
    if parsed.hostname not in LOKALE_HOSTS:
        raise RuntimeError(f"Geweigerd: {parsed.hostname} is geen lokale server. Alleen 127.0.0.1/localhost is toegestaan.")
    return url


def _is_tijdelijk(fout):
    """Verbindingsfout of 5xx: één herkansing waard. Een timeout niet (dat zou de wachttijd verdubbelen)."""
    if isinstance(fout, urllib.error.HTTPError):
        return fout.code >= 500
    if isinstance(fout, (TimeoutError, socket.timeout)):
        return False
    if isinstance(fout, urllib.error.URLError):
        return not isinstance(fout.reason, (TimeoutError, socket.timeout))
    return isinstance(fout, ConnectionError)


def _als_runtime_fout(e, timeout):
    if isinstance(e, urllib.error.HTTPError):
        return RuntimeError(f"LM Studio gaf HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}")
    if isinstance(e, (TimeoutError, socket.timeout)) or (
            isinstance(e, urllib.error.URLError) and isinstance(e.reason, (TimeoutError, socket.timeout))):
        return RuntimeError(f"LM Studio reageerde niet binnen {timeout} s (timeout)")
    if isinstance(e, urllib.error.URLError):
        return RuntimeError(f"LM Studio niet bereikbaar op {BASE_URL}: {e.reason}")
    return RuntimeError(f"LM Studio-fout: {e}")


def _open_met_retry(req, timeout, pogingen=2, wacht=0.5):
    """Open een verzoek; bij een tijdelijke fout één keer opnieuw na een korte pauze."""
    for poging in range(1, pogingen + 1):
        try:
            return _OPENER.open(req, timeout=timeout)
        except (urllib.error.URLError, OSError) as e:
            if poging < pogingen and _is_tijdelijk(e):
                time.sleep(wacht)
                continue
            raise _als_runtime_fout(e, timeout) from e


def _post(pad, body, timeout):
    req = urllib.request.Request(_url(pad), data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with _open_met_retry(req, timeout) as r:
            return json.load(r)
    except (TimeoutError, socket.timeout) as e:  # time-out tijdens het lezen van het antwoord
        raise _als_runtime_fout(e, timeout) from e


def strip_thinking(text):
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S | re.I)
    text = re.sub(r"<thought>.*?</thought>", "", text, flags=re.S | re.I)
    return text.strip()


def parse_json(text):
    text = strip_thinking(text)
    m = re.search(r"```(?:json)?\s*\n(.*?)```", text, flags=re.S)
    if m:
        text = m.group(1)
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, flags=re.S)
        if not m:
            raise RuntimeError(f"Model gaf geen geldige JSON: {text[:300]}")
        obj = json.loads(m.group(0))
    if not isinstance(obj, dict):
        raise RuntimeError(f"Model gaf JSON-type {type(obj).__name__} in plaats van object")
    return obj


def chat(messages, schema=None, model=None, max_tokens=2000, temperature=0.0, timeout=120, denken=None):
    """Stuur een chatverzoek. Met schema: dwing JSON af en geef een dict terug (1 herkansing bij ongeldige JSON)."""
    body = {
        "model": model or MODEL,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    effort = DENKEN if denken is None else denken
    if effort:
        body["reasoning_effort"] = effort
    if schema:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "antwoord", "strict": True, "schema": schema},
        }
    for poging in (1, 2):
        data = _post("/chat/completions", body, timeout)
        keuze = data["choices"][0]
        content = keuze["message"].get("content") or ""
        if not schema:
            return strip_thinking(content)
        try:
            return parse_json(content)
        except (RuntimeError, json.JSONDecodeError):
            if poging == 2 or max_tokens <= 500:
                raise RuntimeError(f"Model gaf geen geldige JSON (finish_reason={keuze.get('finish_reason')}): {content[:200]}")
            body["max_tokens"] = int(max_tokens * 1.5)  # rem op herhaallussen


def _strip_stream_thinking(chunks):
    """Filter <think>...</think> en <thought>...</thought> uit een stream van tekstchunks."""
    buf = ""
    eind_tag = None
    begonnen = False
    for chunk in chunks:
        buf += chunk
        while buf:
            if eind_tag:
                idx = buf.lower().find(eind_tag)
                if idx >= 0:
                    buf = buf[idx + len(eind_tag):]
                    eind_tag = None
                    continue
                if len(buf) >= len(eind_tag):
                    buf = buf[-(len(eind_tag) - 1):]
                break
            m = re.search(r"<(think|thought)>", buf, re.I)
            if m:
                voor = buf[:m.start()]
                if not begonnen:
                    voor = voor.lstrip()
                if voor:
                    begonnen = True
                    yield voor
                eind_tag = f"</{m.group(1).lower()}>"
                buf = buf[m.end():]
                continue
            lt = buf.rfind("<")
            if lt >= 0:
                staart = buf[lt:].lower()
                if any(tag.startswith(staart) for tag in ("<think>", "<thought>")):
                    voor = buf[:lt]
                    if not begonnen:
                        voor = voor.lstrip()
                    if voor:
                        begonnen = True
                        yield voor
                    buf = buf[lt:]
                    break
            uit = buf if begonnen else buf.lstrip()
            buf = ""
            if uit:
                begonnen = True
                yield uit
    if not eind_tag and buf:
        uit = buf if begonnen else buf.lstrip()
        if uit:
            yield uit


def _sse_deltas(resp):
    for regel in resp:
        regel = regel.decode("utf-8", "replace").strip()
        if not regel.startswith("data:"):
            continue
        data = regel[5:].strip()
        if data == "[DONE]":
            break
        choices = json.loads(data).get("choices") or []
        if not choices:
            continue
        delta = choices[0].get("delta", {}).get("content")
        if delta:
            yield delta


def stream(messages, model=None, max_tokens=2000, temperature=0.0, timeout=120, denken=None):
    """Streamt tekst (geen JSON) als losse stukjes; voor een chatscherm dat meteen begint te schrijven."""
    body = {"model": model or MODEL, "messages": messages, "temperature": temperature,
            "max_tokens": max_tokens, "stream": True}
    effort = DENKEN if denken is None else denken
    if effort:
        body["reasoning_effort"] = effort
    req = urllib.request.Request(_url("/chat/completions"), data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with _open_met_retry(req, timeout) as r:
            yield from _strip_stream_thinking(_sse_deltas(r))
    except (TimeoutError, socket.timeout) as e:
        raise _als_runtime_fout(e, timeout) from e


def embed(texts, model, timeout=120):
    data = _post("/embeddings", {"model": model, "input": texts}, timeout)
    return [d["embedding"] for d in sorted(data["data"], key=lambda d: d["index"])]


def modellen():
    with _OPENER.open(_url("/models"), timeout=5) as r:
        return [m["id"] for m in json.load(r).get("data", [])]


def _base_origin():
    parsed = urllib.parse.urlparse(_url("/models"))
    return f"{parsed.scheme}://{parsed.netloc}"


def embed_modellen(timeout=3):
    """Geef (geladen, alle) echte embedding-modellen uit LM Studio terug, met voorkeur voor meertalige modellen."""
    def prio(x):
        xl = x.lower()
        if any(t in xl for t in ("bge-m3", "multilingual", "qwen3")):
            return (0, xl)
        if "nomic" in xl:
            return (2, xl)
        return (1, xl)

    try:
        with _OPENER.open(_base_origin() + "/api/v0/models", timeout=timeout) as r:
            data = json.load(r).get("data", [])
        alle = sorted({m["id"] for m in data if m.get("type") == "embeddings" and m.get("id")}, key=prio)
        geladen = sorted({m["id"] for m in data
                          if m.get("type") == "embeddings" and m.get("state") == "loaded" and m.get("id")}, key=prio)
        return geladen, alle
    except Exception:  # noqa: BLE001
        try:
            alle = sorted({m for m in modellen() if "embed" in m.lower()}, key=prio)
            return [], alle
        except Exception:  # noqa: BLE001
            return [], []


def status():
    """Is LM Studio bereikbaar en staat het model in de lijst?"""
    try:
        ids = modellen()
        return {"bereikbaar": True, "model": MODEL, "modellen": ids}
    except Exception as e:  # noqa: BLE001
        return {"bereikbaar": False, "model": MODEL, "modellen": [], "fout": str(e)}
