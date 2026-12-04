"""Tiny HTTP server (standard library only): the input page plus a JSON API.

  GET  /                 the input page (static files from input_page/)
  GET  /api/health       {"status": "ok"}
  GET  /api/capabilities  enabled historical data providers
  POST /api/history      observed historical replay
  POST /api/model        FF3 fit and walk-forward evaluation
  POST /api/forecast     equity factor scenarios
  POST /api/analyze      intake JSON -> backtest + retirement projection rows
  POST /api/project      {asset_type, amount, years, ...} -> several projections of one holding
  POST /api/compare  {client, current_portfolio, proposed_portfolio, scenarios} -> CI vs PI after tax: plain, bad years first, Monte Carlo
  POST /api/compare_intake  the intake form JSON -> verdict (Switch / Leans switch / Leans keep / Keep / Needs cost basis) per option, ranking, projections
  POST /api/score  {client, current_portfolio, proposed_options, scenario} -> 0-100 score per holding and portfolio (scoring/)
  POST /api/score_intake  the intake form JSON -> the same scores, Base scenario
  POST /api/recommend_intake  the intake form JSON -> best portfolio (advisor's options vs generated moves, by score; recommend/)
  POST /api/stock_search  {q, limit, kind} -> stocks saved in data/stocks (kind "stock") or coins in data/crypto (kind "crypto")
       that match (ticker or name), for the page's dropdown
  POST /api/project_portfolios  {portfolios: [{name, holdings}], years, ...} -> portfolios on shared paths
  POST /api/switch_backtest  intake form or projection input [+ backtest {start, end, scenario, income_tax,
       gain_tax, tickers}] -> CI vs PI switch replayed on real history: yearly, later switch, monthly, T-bill model
  POST /api/switch_backtest/funds | /tbills | /annuities   the same, with only that script's history sources
  POST /api/client_proposal  completed dashboard analysis -> proposal PDF
  POST /api/results_csv  the intake form JSON -> results.csv for that client (server/results.py columns)

Binds to 127.0.0.1 by default. Nothing is stored; every request is computed afresh.

The slow analyses run in worker processes (server/parallel.py), one core each, so the page's requests do not wait for
each other. --workers 0 (or LPL_WORKERS=0) runs everything in the server's own process instead.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import parallel, results, roth, service, warmup, withdrawal
from .cache import memoize_by_payload
from scoring import api as scoring_api
from recommend import api as recommend_api
from . import stock_search

WEB_DIR = Path(__file__).resolve().parent.parent / "input_page"
MAX_BODY = 1_000_000
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".json": "application/json", ".ico": "image/x-icon",
                 ".woff2": "font/woff2"}
ROUTES = {"/api/analyze": service.analyze, "/api/project": service.project,
          "/api/history": service.history, "/api/model": service.model, "/api/forecast": service.forecast,
          "/api/project_portfolios": service.project_portfolios, "/api/compare": service.compare,
          "/api/compare_intake": service.compare_intake,
          # the four slow simulation routes below give the same answer for the same request (fixed seed), so a repeat
          # run of unchanged inputs is answered from the last one (server/cache.py), as the comparison already is
          "/api/score": scoring_api.score, "/api/score_intake": memoize_by_payload()(scoring_api.score_intake),
          "/api/recommend_intake": memoize_by_payload()(recommend_api.recommend_intake),
          "/api/roth_intake": memoize_by_payload()(roth.roth_intake),
          "/api/withdrawal_intake": memoize_by_payload()(withdrawal.withdrawal_intake),
          "/api/stock_search": stock_search.search, "/api/stock_lookup": service.stock_lookup, "/api/industries": service.industries,
          "/api/switch_backtest": service.switch_backtest,
          "/api/client_proposal": service.client_proposal,
          "/api/results_csv": results.results_csv,
          **{f"/api/switch_backtest/{kind}": (lambda payload, kind=kind: service.switch_backtest(payload, kind))
             for kind in ("funds", "tbills", "annuities")}}


# Routes run whole in a worker process when the server has workers. None by default: the simulation routes
# (comparison, score, recommendation, Roth, spending) already spread their simulated markets or plans over the workers
# from the server's process (server/parallel.py, server/withdrawal.py), and the backtests spend their time loading
# price history, which stays loaded in the server's process and would be loaded again in every worker.
POOLED: set[str] = set()


def _not_a_number(token: str):
    """json.loads accepts NaN and Infinity, which no calculation here can use: refuse them as bad input."""
    raise ValueError(f"{token} is not a valid number in the request")


class Handler(BaseHTTPRequestHandler):
    server_version = "LPLTransition/0.1"

    def log_message(self, format, *args):  # quieter than the default
        sys.stderr.write("%s - %s\n" % (self.address_string(), format % args))

    def _send(self, status: int, body: bytes, content_type: str, filename: str | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, data) -> None:
        try:
            body = json.dumps(data, allow_nan=False).encode("utf-8")
        except ValueError:   # a NaN or infinity in a result is the server's fault, not the client's
            traceback.print_exc()
            status, body = HTTPStatus.INTERNAL_SERVER_ERROR, b'{"error": "Internal error: a result was not a number; see the server log"}'
        self._send(status, body, "application/json")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/health":
            return self._json(HTTPStatus.OK, {"status": "ok"})
        if path == "/api/capabilities":
            return self._json(HTTPStatus.OK, service.capabilities())
        try:
            target = (WEB_DIR / ("index.html" if path == "/" else path.lstrip("/"))).resolve()
        except (ValueError, OSError):   # a path the file system cannot hold (a NUL byte, too long)
            return self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
        if (WEB_DIR.resolve() not in target.parents or not target.is_file()
                or target.suffix not in CONTENT_TYPES):
            return self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
        self._send(HTTPStatus.OK, target.read_bytes(), CONTENT_TYPES[target.suffix])

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        handler = ROUTES.get(path)
        if handler is None:
            return self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self._json(HTTPStatus.LENGTH_REQUIRED, {"error": "Content-Length is required"})
        if length < 0 or length > MAX_BODY:
            self.close_connection = True
            return self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Request body too large"})
        try:
            payload = json.loads(self.rfile.read(length) or b"null", parse_constant=_not_a_number)
            pooled = path in POOLED and getattr(self.server, "pooled", False)
            result = parallel.run(handler, payload) if pooled else handler(payload)
            if path == "/api/client_proposal":
                return self._send(HTTPStatus.OK, result, "application/pdf", "client-proposal.pdf")
            if path == "/api/results_csv":
                return self._send(HTTPStatus.OK, result, "text/csv; charset=utf-8", "results.csv")
            return self._json(HTTPStatus.OK, result)
        except (ValueError, KeyError, TypeError) as error:  # bad input (JSONDecodeError is a ValueError)
            return self._json(HTTPStatus.BAD_REQUEST, {"error": str(error) or error.__class__.__name__})
        except RuntimeError as error:
            return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(error)})
        except OSError as error:   # a data file could not be read: say so without the server's paths
            traceback.print_exc()
            return self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": f"A data file could not be read ({error.__class__.__name__}); see the server log"})
        except Exception:  # never leak internals to the browser
            traceback.print_exc()
            return self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Internal error; see the server log"})


def _interrupt(*_):
    raise KeyboardInterrupt


def make_server(host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), Handler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--workers", type=int, help="Worker processes for the slow analyses (default: one per core but one; 0: none)")
    parser.add_argument("--no-preload", action="store_true", help="Do not load market and tax data before listening (it is then read by the first analysis)")
    args = parser.parse_args(argv)
    if args.workers is not None:
        os.environ["LPL_WORKERS"] = str(max(0, args.workers))
    if not args.no_preload:   # before the workers start, so they begin with the data already loaded
        print("Loading market history and tax tables…", flush=True)
        print(f"  ready in {warmup.preload():.1f}s", flush=True)
    started = parallel.start()   # before the server listens: the workers are created while there is one thread
    for name in ("SIGTERM", "SIGHUP"):   # a kill or a closed terminal stops the workers too, as Ctrl+C does
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _interrupt)
    server = make_server(args.host, args.port)
    server.pooled = started > 0
    print(f"Serving http://{args.host}:{server.server_address[1]}  (Ctrl+C to stop; "
          + (f"{started} worker processes" if started else "no worker processes") + ")")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped")
    finally:
        server.server_close()
        parallel.stop()
    if started:
        # A worker stopped while it was sending an answer leaves half a message behind, and the interpreter's normal
        # exit would wait for the rest of it for ever. Everything is closed by now, so leave directly.
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0)
    return 0
