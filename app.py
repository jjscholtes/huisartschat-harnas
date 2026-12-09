#!/usr/bin/env python3
"""Lokale testpagina voor het harnas. Luistert alleen op 127.0.0.1.

  python3 app.py            → http://127.0.0.1:8765
  python3 app.py --port 9000
"""

import argparse
import hmac
import json
import os
import secrets
import socket
import threading
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from harnas import chat, kennis, llm, rodevlaggen, taken

ROOT = Path(__file__).resolve().parent
MAX_BODY = 1_000_000
COOKIE = "harnas_token"

# LM Studio verwerkt verzoeken één voor één; wie wacht ziet dat in het scherm in plaats van een hangende pagina
_MODEL_SLOT = threading.Lock()


class _BodyTeGroot(Exception):
    pass


ACTIES = {
    "/api/vraag": lambda b: taken.vraag(b["vraag"], model=b.get("model"), met_bronnen=b.get("met_bronnen", True),
                                        claims=b.get("claimcheck", False), denken=b.get("denken")),
    "/api/econsult": lambda b: taken.econsult(b["bericht"], b.get("context", ""), model=b.get("model"),
                                              claims=b.get("claimcheck", False), denken=b.get("denken")),
    "/api/verwijsbrief": lambda b: taken.verwijsbrief(b["notities"], b.get("context", ""), b.get("specialisme", ""),
                                                      model=b.get("model"), denken=b.get("denken")),
    "/api/triage": lambda b: taken.triage(b["notities"], b["ingangsklacht"], b["urgentie"],
                                          model=b.get("model"), denken=b.get("denken")),
}


class Handler(BaseHTTPRequestHandler):
    def _json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _lokaal_verzoek(self):
        toegestaan = {h.lower() for h in getattr(self.server, "toegestane_hosts", llm.LOKALE_HOSTS)}
        host = self.headers.get("Host", "")
        if host and (urllib.parse.urlparse(f"http://{host}").hostname or "").lower() not in toegestaan:
            return False
        origin = self.headers.get("Origin")
        if origin is not None and (urllib.parse.urlparse(origin).hostname or "").lower() not in toegestaan:
            return False
        return True

    def _toegang_ok(self):
        """Zonder --token altijd toegestaan; met token alleen met de juiste cookie."""
        token = getattr(self.server, "token", None)
        if not token:
            return True
        for deel in self.headers.get("Cookie", "").split(";"):
            naam, _, waarde = deel.strip().partition("=")
            if naam == COOKIE and hmac.compare_digest(waarde, token):
                return True
        return False

    def _lees_json(self):
        try:
            lengte = int(self.headers.get("Content-Length", 0))
        except ValueError as e:
            raise ValueError("ongeldige Content-Length") from e
        if lengte < 0:
            raise ValueError("negatieve Content-Length")
        if lengte > MAX_BODY:
            raise _BodyTeGroot(f"verzoek groter dan {MAX_BODY} bytes")
        data = json.loads(self.rfile.read(lengte) or b"{}")
        if not isinstance(data, dict):
            raise ValueError("JSON-object verwacht")
        return data

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        pad = url.path
        token = getattr(self.server, "token", None)
        nieuw_cookie = False
        if token:
            gegeven = urllib.parse.parse_qs(url.query).get("token", [""])[0]
            if gegeven and hmac.compare_digest(gegeven, token):
                nieuw_cookie = True
            elif not self._toegang_ok():
                return self._json({"fout": "toegang geweigerd: open de link met ?token=… uit de serverconsole"}, 401)
        pagina = {"/": "chat.html", "/chat": "chat.html"}.get(pad)
        if pagina:
            body = (ROOT / "static" / pagina).read_bytes()
            self.send_response(200)
            if nieuw_cookie:
                self.send_header("Set-Cookie", f"{COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/")
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif pad == "/api/status":
            self._json({**llm.status(), "embed": kennis.embed_status(),
                        "ingangsklachten": list(rodevlaggen.TRIAGE["ingangsklachten"]),
                        "urgenties": rodevlaggen.TRIAGE["urgenties"]})
        else:
            self._json({"fout": "niet gevonden"}, 404)

    def _chat(self):
        """Streamt het antwoord als regels JSON (één gebeurtenis per regel)."""
        try:
            body = self._lees_json()
            berichten = body.get("berichten")
            if not isinstance(berichten, list) or not berichten or not all(
                isinstance(m, dict) and isinstance(m.get("role"), str) and isinstance(m.get("content"), str)
                for m in berichten
            ):
                raise ValueError("berichten moet een niet-lege lijst met {role, content} zijn")
        except _BodyTeGroot as e:
            return self._json({"fout": str(e)}, 413)
        except (ValueError, json.JSONDecodeError) as e:
            return self._json({"fout": str(e)}, 400)

        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            if _MODEL_SLOT.locked():  # een ander verzoek gebruikt het model: meld dat meteen
                self.wfile.write((json.dumps({"type": "wachtrij"}) + "\n").encode("utf-8"))
                self.wfile.flush()
            with _MODEL_SLOT:
                if body.get("modus") == "patient":
                    gebeurtenissen = chat.patientbericht(berichten, body.get("info"), model=body.get("model"),
                                                         denken=body.get("denken"))
                elif body.get("modus") == "herstel":
                    gebeurtenissen = chat.herstel(berichten, body.get("problemen"), body.get("info"),
                                                  model=body.get("model"), denken=body.get("denken"))
                else:
                    gebeurtenissen = chat.beantwoord(berichten, model=body.get("model"), denken=body.get("denken"))
                for e in gebeurtenissen:
                    self.wfile.write((json.dumps(e, ensure_ascii=False) + "\n").encode("utf-8"))
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            try:
                self.wfile.write((json.dumps({"type": "fout", "fout": str(e)}, ensure_ascii=False) + "\n").encode("utf-8"))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                return

    def do_POST(self):
        if not self._lokaal_verzoek():
            return self._json({"fout": "alleen lokale verzoeken toegestaan"}, 403)
        if not self._toegang_ok():
            return self._json({"fout": "toegang geweigerd"}, 401)
        pad = urllib.parse.urlparse(self.path).path
        if pad == "/api/chat":
            return self._chat()
        actie = ACTIES.get(pad)
        if not actie:
            return self._json({"fout": "niet gevonden"}, 404)
        try:
            body = self._lees_json()
            with _MODEL_SLOT:
                resultaat = actie(body)
            self._json(resultaat)
        except _BodyTeGroot as e:
            self._json({"fout": str(e)}, 413)
        except (KeyError, ValueError, json.JSONDecodeError) as e:
            self._json({"fout": f"ongeldige invoer: {e}"}, 400)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self._json({"fout": str(e)}, 500)

    def log_message(self, fmt, *args):  # geen patiënttekst in logs: alleen methode, pad en status
        pad = urllib.parse.urlparse(self.path).path
        print(f"{self.command} {pad} {args[1] if len(args) > 1 else ''}")


def _lan_hosts():
    """Bepaal het eigen LAN-IP en lokale hostnaam voor --lan zonder netwerkverkeer."""
    lan_ip = None
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            lan_ip = s.getsockname()[0]
    except OSError:
        pass
    host = (socket.gethostname() or "").strip().lower()
    extra = {h for h in (lan_ip, host) if h}
    if host and not host.endswith(".local"):
        extra.add(f"{host}.local")
    elif host.endswith(".local"):
        extra.add(host[:-6])
    return lan_ip, extra


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--lan", action="store_true", help="Ook bereikbaar op het lokale netwerk (thuis-wifi)")
    ap.add_argument("--token", nargs="?", const="auto", default=os.environ.get("HARNAS_TOKEN"),
                    help="Toegangstoken voor de webpagina (zonder waarde: willekeurig token); aanbevolen bij --lan")
    a = ap.parse_args()
    bind_host = "0.0.0.0" if a.lan else "127.0.0.1"
    srv = ThreadingHTTPServer((bind_host, a.port), Handler)
    srv.token = (secrets.token_urlsafe(16) if a.token == "auto" else a.token) or None
    lan_url = ""
    if a.lan:
        lan_ip, extra = _lan_hosts()
        srv.toegestane_hosts = set(llm.LOKALE_HOSTS) | extra
        if lan_ip:
            lan_url = f"  ·  LAN: http://{lan_ip}:{a.port}" + (f"/?token={srv.token}" if srv.token else "")
    if a.lan:
        print("LET OP: --lan stuurt verkeer onversleuteld (http) over het netwerk. Gebruik alleen op een vertrouwd "
              "netwerk en met fictieve of geanonimiseerde gegevens."
              + ("" if srv.token else " Tip: start met --token voor een toegangstoken."))
    elif srv.token:
        print(f"Toegangstoken actief: open http://127.0.0.1:{a.port}/?token={srv.token}")
    emb = kennis.embed_status()
    emb_info = emb["model"] or "uit"
    print(f"Chat op http://127.0.0.1:{a.port}{lan_url}  (model: {llm.MODEL}, embed: {emb_info}, LM Studio: {llm.BASE_URL})")
    srv.serve_forever()


if __name__ == "__main__":
    main()
