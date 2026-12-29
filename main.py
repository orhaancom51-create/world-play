import os
import json
import sqlite3
import asyncio
import secrets
from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse

DB_PATH = os.environ.get("DATABASE_PATH", "world_play.db")
rooms = {}
rooms_lock = asyncio.Lock()

def init_db():
    with sqlite3.connect(DB_PATH) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS scores (
                player TEXT PRIMARY KEY,
                points INTEGER NOT NULL DEFAULT 0
            )
        """)
        db.commit()

@asynccontextmanager
async def lifespan(app):
    init_db()
    yield

app = FastAPI(title="WORLD PLAY", lifespan=lifespan)

HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WORLD PLAY</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#101827;color:#fff;font-family:Arial,sans-serif}
header{text-align:center;padding:26px 15px;background:#17243a}h1{color:#39d6c5;margin:0;font-size:36px}
main{max-width:900px;margin:24px auto;padding:0 16px}.panel{background:#1c2b43;padding:22px;border-radius:14px;margin-bottom:18px}
input{padding:12px;border:0;border-radius:8px;max-width:100%;width:280px;margin:6px 4px 6px 0}
button{padding:12px 17px;border:0;border-radius:8px;background:#19b9a9;color:#071b25;font-weight:bold;cursor:pointer;margin:4px}
button:disabled{opacity:.5;cursor:not-allowed}.board{display:grid;grid-template-columns:repeat(3, minmax(65px,90px));gap:7px;margin:16px 0}
.cell{height:85px;font-size:30px;background:#e8f0fa;color:#132238}
.small{color:#cbd5e1}.status{min-height:26px;color:#7ce8dc}
table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:9px;border-bottom:1px solid #53647b}
@media(max-width:500px){h1{font-size:29px}.panel{padding:16px}.cell{height:72px}}
</style></head>
<body>
<header><h1>WORLD PLAY</h1><p>Play. Compete. Win. Around the World.</p></header>
<main>
<section class="panel">
<h2>Global Tic Tac Toe</h2>
<p class="small">Create a room and share its code with a player anywhere in the world.</p>
<label>Your player name</label><br><input id="name" maxlength="20" placeholder="Your name">
<br><button id="create">Create room</button>
<input id="roomcode" maxlength="6" placeholder="Room code">
<button id="join">Join room</button>
<p id="connection" class="status">Not connected to a room.</p>
<p id="roominfo" class="small"></p>
<div class="board" id="board"></div>
<p id="status" class="status">Create or join a room to play.</p>
<button id="restart">New round</button>
</section>
<section class="panel">
<h2>Global leaderboard</h2><button id="refresh">Refresh scores</button>
<table><thead><tr><th>Player</th><th>Points</th></tr></thead><tbody id="scores"></tbody></table>
</section>
</main>
<script>
let ws=null, room="", token="", mark="", board=Array(9).fill(""), turn="X", finished=false;
const $=id=>document.getElementById(id);
function draw(){
 const area=$("board"); area.innerHTML="";
 board.forEach((v,i)=>{const b=document.createElement("button");b.className="cell";b.textContent=v;
 b.disabled=!ws||ws.readyState!==1||finished||v!==""||turn!==mark;
 b.onclick=()=>send({type:"move",index:i});area.appendChild(b);});
}
function send(obj){if(ws&&ws.readyState===1)ws.send(JSON.stringify(obj));}
function connect(code){
 if(ws)ws.close();
 room=code;
 const scheme=location.protocol==="https:"?"wss":"ws";
 ws=new WebSocket(`${scheme}://${location.host}/ws/${encodeURIComponent(code)}`);
 $("connection").textContent="Connecting...";
 ws.onopen=()=>send({type:"join",name:$("name").value.trim()||"Player"});
 ws.onmessage=e=>{
  const m=JSON.parse(e.data);
  if(m.type==="joined"){token=m.token;mark=m.mark;$("connection").textContent="Connected as player "+mark;}
  if(m.type==="state"){board=m.board;turn=m.turn;finished=m.finished;mark=m.mark||mark;
   $("roominfo").textContent="Room: "+room+" | Players: "+m.players+"/2";
   $("status").textContent=m.message||("Player "+turn+"'s turn");draw();}
  if(m.type==="error")$("status").textContent=m.message;
 };
 ws.onclose=()=>{$("connection").textContent="Disconnected.";draw();};
 ws.onerror=()=>{$("connection").textContent="Connection error. Check the server.";};
}
$("create").onclick=async()=>{
 const r=await fetch("/api/rooms",{method:"POST"});const d=await r.json();
 if(d.code){$("roomcode").value=d.code;connect(d.code);}
 else $("status").textContent=d.error||"Could not create room.";
};
$("join").onclick=()=>{const c=$("roomcode").value.trim().toUpperCase();if(c.length!==6){$("status").textContent="Enter a 6-character room code.";return;}connect(c);};
$("restart").onclick=()=>send({type:"restart"});
$("refresh").onclick=loadScores;
async function loadScores(){
 const r=await fetch("/api/scores");const d=await r.json();const body=$("scores");body.innerHTML="";
 d.forEach(row=>{const tr=document.createElement("tr");const a=document.createElement("td"),b=document.createElement("td");a.textContent=row.player;b.textContent=row.points;tr.append(a,b);body.append(tr);});
}
for(let i=0;i<9;i++){const b=document.createElement("button");b.className="cell";b.disabled=true;$("board").append(b);}
loadScores();
</script></body></html>"""

@app.get("/", response_class=HTMLResponse)
async def home():
    return HTML

@app.get("/health")
async def health():
    return {"status": "ok", "app": "WORLD PLAY"}

@app.get("/api/scores")
async def get_scores():
    with sqlite3.connect(DB_PATH) as db:
        rows = db.execute("SELECT player, points FROM scores ORDER BY points DESC LIMIT 50").fetchall()
    return [{"player": p, "points": n} for p, n in rows]

@app.post("/api/rooms")
async def create_room():
    async with rooms_lock:
        for _ in range(20):
            code = secrets.token_hex(3).upper()
            if code not in rooms:
                rooms[code] = {"board": [""] * 9, "turn": "X", "players": {}, "finished": False}
                return {"code": code}
    return JSONResponse({"error": "Could not create a room. Try again."}, status_code=503)

def get_winner(board):
    lines = [(0,1,2),(3,4,5),(6,7,8),(0,3,6),(1,4,7),(2,5,8),(0,4,8),(2,4,6)]
    for a,b,c in lines:
        if board[a] and board[a] == board[b] == board[c]:
            return board[a]
    return "draw" if all(board) else None

async def send_state(room_code, message=""):
    room = rooms.get(room_code)
    if not room:
        return
    winner = get_winner(room["board"])
    for mark, socket in list(room["players"].items()):
        payload = {"type":"state","board":room["board"],"turn":room["turn"],
                   "finished":room["finished"],"players":len(room["players"]),
                   "mark":mark,"message":message}
        try:
            await socket.send_text(json.dumps(payload))
        except Exception:
            pass

async def award(player, points=10):
    player = player[:20].strip() or "Player"
    with sqlite3.connect(DB_PATH) as db:
        db.execute("""
            INSERT INTO scores(player, points) VALUES(?, ?)
            ON CONFLICT(player) DO UPDATE SET points = points + excluded.points
        """, (player, points))
        db.commit()

@app.websocket("/ws/{room_code}")
async def room_socket(websocket: WebSocket, room_code: str):
    room_code = room_code.upper()
    await websocket.accept()
    async with rooms_lock:
        room = rooms.get(room_code)
        if room is None:
            await websocket.send_text(json.dumps({"type":"error","message":"Room not found."}))
            await websocket.close()
            return
        if len(room["players"]) >= 2:
            await websocket.send_text(json.dumps({"type":"error","message":"Room is full."}))
            await websocket.close()
            return
        mark = "X" if "X" not in room["players"] else "O"
        room["players"][mark] = websocket

    await websocket.send_text(json.dumps({"type":"joined","mark":mark,"token":secrets.token_urlsafe(12)}))
    await send_state(room_code, "Waiting for another player." if len(room["players"]) < 2 else "Game started. X plays first.")
    try:
        while True:
            data = json.loads(await websocket.receive_text())
            if data.get("type") == "move":
                async with rooms_lock:
                    room = rooms.get(room_code)
                    if not room or len(room["players"]) != 2 or room["finished"]:
                        continue
                    index = data.get("index")
                    if not isinstance(index, int) or not 0 <= index <= 8:
                        continue
                    if mark != room["turn"] or room["board"][index]:
                        continue
                    room["board"][index] = mark
                    result = get_winner(room["board"])
                    if result:
                        room["finished"] = True
                    else:
                        room["turn"] = "O" if mark == "X" else "X"
                if result in ("X", "O"):
                    winner_socket = room["players"].get(result)
                    # Names are supplied at join and retained for score attribution.
                    winner_name = room.get("names", {}).get(result, "Player " + result)
                    await award(winner_name)
                    await send_state(room_code, "Player " + result + " wins! +10 points.")
                elif result == "draw":
                    await send_state(room_code, "Draw game.")
                else:
                    await send_state(room_code, "Player " + room["turn"] + "'s turn.")
            elif data.get("type") == "restart":
                async with rooms_lock:
                    room = rooms.get(room_code)
                    if room and len(room["players"]) == 2:
                        room["board"] = [""] * 9
                        room["turn"] = "X"
                        room["finished"] = False
                await send_state(room_code, "New round. X plays first.")
            elif data.get("type") == "join":
                name = str(data.get("name", "Player"))[:20].strip() or "Player"
                async with rooms_lock:
                    room = rooms.get(room_code)
                    if room:
                        room.setdefault("names", {})[mark] = name
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        async with rooms_lock:
            room = rooms.get(room_code)
            if room and room["players"].get(mark) is websocket:
                del room["players"][mark]
                if not room["players"]:
                    rooms.pop(room_code, None)
                else:
                    await send_state(room_code, "The other player disconnected.")
