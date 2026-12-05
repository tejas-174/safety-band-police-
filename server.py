"""Police alert prototype backend (Flask).

A citizen sends a help request with their location to a nearby police station.
The station must accept or decline it manually. If it declines or does not
answer within RESPONSE_S seconds, the request moves to the next nearest station.

Requests are kept in memory and are lost when the server restarts.
"""
import hmac
import math
import os
import re
import secrets
import threading
import time

from flask import Flask, abort, jsonify, request, send_from_directory

BASE = os.path.dirname(os.path.abspath(__file__))



def _find_web():
    """Use the web/ folder if it exists, otherwise fall back to the folder next to server.py."""
    for d in (os.path.join(BASE, "web"), BASE):
        if os.path.isfile(os.path.join(d, "index.html")):
            return d
    return os.path.join(BASE, "web")


WEB = _find_web()
PUBLIC_FILES = {"index.html", "police.html", "common.js", "style.css"}  # only these are served
PASSCODE = os.environ.get("STATION_PASSCODE", "police123")  # change this
RESPONSE_S = 60          # seconds a station has to accept
KEEP_S = 24 * 60 * 60    # delete requests after 24 h

app = Flask(__name__, static_folder=None)
lock = threading.Lock()
db = {}       # request id -> request dict
by_ip = {}    # ip -> list of recent request timestamps


# ---------- helpers ----------
def clean(v, n):
    return ("" if v is None else str(v)).strip()[:n]


def num(v):
    try:
        f = float(v)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def current(r):
    return r["candidates"][r["idx"]] if r["idx"] < len(r["candidates"]) else None


def seconds_left(r):
    return max(0, math.ceil(r["assignedAt"] + RESPONSE_S - time.time()))


def advance(r, event):
    cur = current(r)
    r["log"].append({"t": time.time(), "event": event, "station": cur["name"] if cur else None})
    r["idx"] += 1
    if r["idx"] >= len(r["candidates"]):
        r["status"] = "unanswered"
    else:
        r["assignedAt"] = time.time()


def tick():
    """Move unanswered requests to the next station and delete old ones."""
    now = time.time()
    for rid in list(db):
        r = db[rid]
        if r["status"] == "pending" and now - r["assignedAt"] > RESPONSE_S:
            advance(r, "timeout")
        if now - r["createdAt"] > KEEP_S:
            del db[rid]


def body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def station_only(fn):
    def wrapper(*a, **kw):
        given = request.headers.get("x-passcode", "")
        if not hmac.compare_digest(given.encode(), PASSCODE.encode()):
            return jsonify(error="Wrong passcode"), 401
        return fn(*a, **kw)
    wrapper.__name__ = fn.__name__
    return wrapper


# ---------- pages ----------
@app.route("/")
def home():
    return send_from_directory(WEB, "index.html")


@app.route("/<name>")
def public_file(name):
    if name not in PUBLIC_FILES:
        abort(404)
    return send_from_directory(WEB, name)


# ---------- citizen side ----------
@app.post("/api/requests")
def create_request():
    b = body()
    with lock:
        tick()
        ip = request.remote_addr
        recent = [t for t in by_ip.get(ip, []) if time.time() - t < 600]
        if len(recent) >= 5:
            return jsonify(error="Too many requests. Please wait a few minutes."), 429

        lat, lon = num(b.get("lat")), num(b.get("lon"))
        if lat is None or lon is None or abs(lat) > 90 or abs(lon) > 180:
            return jsonify(error="Invalid location"), 400
        # SOS needs only a location. Name and phone are optional.
        name, phone = clean(b.get("name"), 60), clean(b.get("phone"), 20)
        if phone and not re.fullmatch(r"[0-9+\-\s]{7,20}", phone):
            phone = ""

        candidates = []
        for c in (b.get("candidates") or [])[:5]:
            if not isinstance(c, dict):
                continue
            clat, clon = num(c.get("lat")), num(c.get("lon"))
            cid = clean(c.get("id"), 60)
            if cid and clat is not None and clon is not None:
                candidates.append({"id": cid, "name": clean(c.get("name"), 100), "lat": clat, "lon": clon})
        if not candidates:
            return jsonify(error="No police station selected"), 400

        rid = secrets.token_hex(8)
        db[rid] = {
            "id": rid, "name": name, "phone": phone, "message": clean(b.get("message"), 300),
            "lat": lat, "lon": lon, "accuracy": num(b.get("accuracy")), "locAt": time.time(),
            "candidates": candidates, "idx": 0, "status": "pending",
            "createdAt": time.time(), "assignedAt": time.time(), "acceptedBy": None, "log": [],
        }
        by_ip[ip] = recent + [time.time()]
        return jsonify(id=rid)


@app.get("/api/requests/<rid>")
def request_status(rid):
    with lock:
        tick()
        r = db.get(rid)
        if not r:
            return jsonify(error="Not found"), 404
        cur = current(r)
        done = r["status"] in ("accepted", "resolved")
        return jsonify(
            status=r["status"],
            stationName=r["acceptedBy"]["stationName"] if done else (cur["name"] if cur else ""),
            secondsLeft=seconds_left(r) if r["status"] == "pending" else 0,
            tried=min(r["idx"] + 1, len(r["candidates"])), total=len(r["candidates"]),
            eta=(r["acceptedBy"] or {}).get("eta", ""), note=(r["acceptedBy"] or {}).get("note", ""),
        )


@app.post("/api/requests/<rid>/cancel")
def cancel(rid):
    with lock:
        r = db.get(rid)
        if not r:
            return jsonify(error="Not found"), 404
        if r["status"] in ("pending", "accepted"):
            r["status"] = "cancelled"
        return jsonify(status=r["status"])


@app.post("/api/requests/<rid>/location")
def update_location(rid):
    """The citizen's phone sends fresh coordinates while the SOS is active (live location)."""
    b = body()
    lat, lon = num(b.get("lat")), num(b.get("lon"))
    if lat is None or lon is None or abs(lat) > 90 or abs(lon) > 180:
        return jsonify(error="Invalid location"), 400
    with lock:
        r = db.get(rid)
        if not r:
            return jsonify(error="Not found"), 404
        if r["status"] in ("pending", "accepted"):
            r["lat"], r["lon"], r["accuracy"], r["locAt"] = lat, lon, num(b.get("accuracy")), time.time()
        return jsonify(ok=True)


# ---------- police station side (passcode needed) ----------
@app.get("/api/station/requests")
@station_only
def station_requests():
    sid = clean(request.args.get("stationId"), 60)
    with lock:
        tick()
        mine = []
        for r in db.values():
            cur = current(r)
            if (r["status"] == "pending" and cur and cur["id"] == sid) or \
               (r["status"] == "accepted" and r["acceptedBy"]["stationId"] == sid):
                mine.append({
                    "id": r["id"], "status": r["status"], "name": r["name"], "phone": r["phone"],
                    "message": r["message"], "lat": r["lat"], "lon": r["lon"],
                    "createdAt": int(r["createdAt"] * 1000), "secondsLeft": seconds_left(r),
                    "ageSeconds": int(time.time() - r["locAt"]), "accuracy": r["accuracy"],
                    "eta": (r["acceptedBy"] or {}).get("eta", ""),
                })
        mine.sort(key=lambda x: x["createdAt"], reverse=True)
        return jsonify(mine)


def _assigned(rid, sid):
    r = db.get(rid)
    cur = current(r) if r else None
    return r if r and r["status"] == "pending" and cur and cur["id"] == sid else None


@app.post("/api/requests/<rid>/accept")
@station_only
def accept(rid):
    b = body()
    sid = clean(b.get("stationId"), 60)
    with lock:
        tick()
        r = _assigned(rid, sid)
        if not r:
            return jsonify(error="This request is no longer assigned to your station"), 409
        r["status"] = "accepted"
        r["acceptedBy"] = {"stationId": sid, "stationName": current(r)["name"],
                           "eta": clean(b.get("eta"), 40), "note": clean(b.get("note"), 200), "at": time.time()}
        return jsonify(ok=True)


@app.post("/api/requests/<rid>/decline")
@station_only
def decline(rid):
    sid = clean(body().get("stationId"), 60)
    with lock:
        tick()
        r = _assigned(rid, sid)
        if not r:
            return jsonify(error="This request is no longer assigned to your station"), 409
        advance(r, "declined")
        return jsonify(ok=True)


@app.post("/api/requests/<rid>/resolve")
@station_only
def resolve(rid):
    sid = clean(body().get("stationId"), 60)
    with lock:
        r = db.get(rid)
        if not r or r["status"] != "accepted" or r["acceptedBy"]["stationId"] != sid:
            return jsonify(error="Cannot resolve"), 409
        r["status"] = "resolved"
        return jsonify(ok=True)
