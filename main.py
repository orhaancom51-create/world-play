
import os
import json
import sqlite3
import asyncio
import secrets

from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    FileResponse,
    Response,
    PlainTextResponse
)


# -----------------------------
# SETTINGS
# -----------------------------

base_dir = Path(__file__).resolve().parent

db_path = os.environ.get(
    "DATABASE_PATH",
    str(base_dir / "world_play.db")
)

google_file = "google3936e98bb9e12678.html"

rooms = {}
rooms_lock = asyncio.Lock()


# -----------------------------
# DATABASE
# -----------------------------

def init_db():
    with sqlite3.connect(db_path) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS scores (
                player TEXT PRIMARY KEY,
                points INTEGER NOT NULL DEFAULT 0
            )
        """)
        db.commit()


def add_points(player, points):
    with sqlite3.connect(db_path) as db:
        db.execute("""
            INSERT INTO scores (player, points)
            VALUES (?, ?)
            ON CONFLICT(player)
            DO UPDATE SET points = points + excluded.points
        """, (player, points))
        db.commit()


def get_scores():
    with sqlite3.connect(db_path) as db:
        rows = db.execute("""
            SELECT player, points
            FROM scores
            ORDER BY points DESC
            LIMIT 20
        """).fetchall()

    return [
        {"player": row[0], "points": row[1]}
        for row in rows
    ]


# -----------------------------
# GAME
# -----------------------------

def new_room():
    return {
        "board": [""] * 9,
        "turn": "X",
        "finished": False,
        "connections": {}
    }


def check_winner(board):
    lines = [
        (0, 1, 2),
        (3, 4, 5),
        (6, 7, 8),
        (0, 3, 6),
        (1, 4, 7),
        (2, 5, 8),
        (0, 4, 8),
        (2, 4, 6)
    ]

    for a, b, c in lines:
        if board[a] and board[a] == board[b] == board[c]:
            return board[a]

    if all(board):
        return "draw"

    return None


async def send_state(room_code, winner=None):
    room = rooms.get(room_code)

    if not room:
        return

    disconnected = []

    for connection, info in list(room["connections"].items()):
        try:
            await connection.send_text(json.dumps({
                "type": "state",
                "board": room["board"],
                "turn": room["turn"],
                "winner": winner,
                "symbol": info["symbol"]
            }))
        except Exception:
            disconnected.append(connection)

    for connection in disconnected:
        room["connections"].pop(connection, None)


async def send_chat(room_code, player, message):
    room = rooms.get(room_code)

    if not room:
        return

    data = json.dumps({
        "type": "chat",
        "player": player,
        "message": message
    })

    disconnected = []

    for connection in list(room["connections"]):
        try:
            await connection.send_text(data)
        except Exception:
            disconnected.append(connection)

    for connection in disconnected:
        room["connections"].pop(connection, None)


# -----------------------------
# START APP
# -----------------------------

@asynccontextmanager
async def lifespan(app):
    init_db()
    yield


app = FastAPI(
    title="WORLD PLAY",
    lifespan=lifespan
)


# -----------------------------
# WEBSITE PAGE
# -----------------------------

HTML = r"""
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">

<title>WORLD PLAY - Free Online Games</title>

<meta name="description"
content="Play free online games, compete with players around the world and collect points on WORLD PLAY.">

<meta name="robots" content="index, follow">
<meta name="theme-color" content="#10172a">

<style>
* {
    box-sizing: border-box;
}

body {
    margin: 0;
    font-family: Arial, sans-serif;
    background: #10172a;
    color: white;
    text-align: center;
}

header {
    background: #182440;
    padding: 28px 12px;
}

header h1 {
    color: #43d9ff;
    font-size: 36px;
    margin: 5px;
}

header p {
    color: #cbd5e1;
}

main {
    width: 94%;
    max-width: 720px;
    margin: 25px auto;
}

.panel {
    background: #1b2945;
    padding: 20px;
    margin: 18px 0;
    border-radius: 15px;
}

input, button {
    padding: 12px;
    margin: 5px;
    border: 0;
    border-radius: 8px;
    font-size: 16px;
}

input {
    max-width: 90%;
}

button {
    background: #16b9e8;
    color: #071321;
    font-weight: bold;
    cursor: pointer;
}

button:hover {
    background: #61ddff;
}

#board {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 8px;
    max-width: 330px;
    margin: 20px auto;
}

.cell {
    aspect-ratio: 1;
    background: #304466;
    border-radius: 10px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 45px;
    cursor: pointer;
}

.cell:hover {
    background: #405b83;
}

#status {
    color: #61ddff;
    font-weight: bold;
}

#chat {
    height: 140px;
    overflow-y: auto;
    background: #10172a;
    padding: 10px;
    text-align: left;
    border-radius: 8px;
    margin: 10px 0;
    overflow-wrap: anywhere;
}

#scores {
    text-align: left;
    line-height: 2;
}

footer {
    padding: 25px;
    color: #aab8cf;
}

@media (max-width: 480px) {
    header h1 {
        font-size: 29px;
    }

    .panel {
        padding: 14px;
    }

    input, button {
        max-width: 100%;
    }
}
</style>
</head>

<body>

<header>
    <h1>WORLD PLAY</h1>
    <p>Play together. Compete worldwide. Win points!</p>
</header>

<main>

<section class="panel">
    <h2>Welcome to WORLD PLAY</h2>
    <p>Free online games for players around the world.</p>
</section>

<section class="panel">
    <h2>Online Tic-Tac-Toe</h2>

    <input id="player" maxlength="20"
           placeholder="Your player name">

    <br>

    <input id="room" maxlength="12"
           placeholder="Room code">

    <br>

    <button onclick="createRoom()">Create room</button>
    <button onclick="joinRoom()">Join room</button>

    <p id="status">Create a room or join a room.</p>

    <div id="board">
        <div class="cell" onclick="play(0)"></div>
        <div class="cell" onclick="play(1)"></div>
        <div class="cell" onclick="play(2)"></div>
        <div class="cell" onclick="play(3)"></div>
        <div class="cell" onclick="play(4)"></div>
        <div class="cell" onclick="play(5)"></div>
        <div class="cell" onclick="play(6)"></div>
        <div class="cell" onclick="play(7)"></div>
        <div class="cell" onclick="play(8)"></div>
    </div>

    <button onclick="resetBoard()">New game</button>
</section>

<section class="panel">
    <h2>Game Chat</h2>

    <div id="chat"></div>

    <input id="message" maxlength="300"
           placeholder="Write a message">

    <button onclick="sendChat()">Send</button>
</section>

<section class="panel">
    <h2>Global Leaderboard</h2>

    <div id="scores">Loading scores...</div>

    <button onclick="loadScores()">Refresh scores</button>
</section>

</main>

<footer>
    WORLD PLAY - Games for everyone, everywhere.
</footer>

<script>
let socket = null;
let mySymbol = "";
let gameBoard = ["", "", "", "", "", "", "", "", ""];

const statusText = document.getElementById("status");
const cells = document.querySelectorAll(".cell");


function playerName() {
    return document.getElementById("player").value.trim()
        || "Guest";
}


function createRoom() {
    const code = Math.random().toString(36)
        .substring(2, 8).toUpperCase();

    document.getElementById("room").value = code;
    connectRoom(code);
}


function joinRoom() {
    const code = document.getElementById("room")
        .value.trim().toUpperCase();

    if (!code) {
        statusText.textContent = "Enter a room code first.";
        return;
    }

    connectRoom(code);
}


function connectRoom(code) {
    if (socket) {
        socket.close();
    }

    mySymbol = "";

    const protocol = location.protocol === "https:"
        ? "wss:" : "ws:";

    const url = protocol + "//" + location.host
        + "/ws/" + encodeURIComponent(code);

    socket = new WebSocket(url);

    socket.onopen = function() {
        socket.send(JSON.stringify({
            type: "join",
            player: playerName()
        }));

        statusText.textContent = "Connected to room " + code;
    };

    socket.onmessage = function(event) {
        const data = JSON.parse(event.data);

        if (data.type === "state") {
            gameBoard = data.board;
            mySymbol = data.symbol || mySymbol;
            drawBoard();

            if (data.winner === "draw") {
                statusText.textContent = "Game ended in a draw!";
            } else if (data.winner) {
                statusText.textContent =
                    "Player " + data.winner + " wins!";
            } else if (!mySymbol) {
                statusText.textContent =
                    "This room already has two players.";
            } else {
                statusText.textContent =
                    "You are " + mySymbol +
                    " | Turn: " + data.turn;
            }

            loadScores();
        }

        if (data.type === "chat") {
            addChat(data.player + ": " + data.message);
        }

        if (data.type === "info") {
            statusText.textContent = data.message;
        }
    };

    socket.onclose = function() {
        statusText.textContent = "Disconnected from room.";
    };

    socket.onerror = function() {
        statusText.textContent = "Connection error.";
    };
}


function play(index) {
    if (!socket || socket.readyState !== WebSocket.OPEN) {
        statusText.textContent = "Join a room first.";
        return;
    }

    socket.send(JSON.stringify({
        type: "move",
        index: index
    }));
}


function resetBoard() {
    if (!socket || socket.readyState !== WebSocket.OPEN) {
        statusText.textContent = "Join a room first.";
        return;
    }

    socket.send(JSON.stringify({
        type: "reset"
    }));
}


function drawBoard() {
    cells.forEach(function(cell, index) {
        cell.textContent = gameBoard[index];
    });
}


function sendChat() {
    const input = document.getElementById("message");
    const message = input.value.trim();

    if (!message || !socket ||
        socket.readyState !== WebSocket.OPEN) {
        return;
    }

    socket.send(JSON.stringify({
        type: "chat",
        message: message
    }));

    input.value = "";
}


function addChat(message) {
    const chat = document.getElementById("chat");
    const line = document.createElement("div");

    line.textContent = message;
    chat.appendChild(line);
    chat.scrollTop = chat.scrollHeight;
}


async function loadScores() {
    const box = document.getElementById("scores");

    try {
        const response = await fetch("/api/scores");
        const data = await response.json();

        box.innerHTML = "";

        if (!data.length) {
            box.textContent = "No scores yet.";
            return;
        }

        data.forEach(function(item, index) {
            const line = document.createElement("div");

            line.textContent =
                (index + 1) + ". " + item.player +
                " - " + item.points + " points";

            box.appendChild(line);
        });

    } catch (error) {
        box.textContent = "Could not load scores.";
    }
}


loadScores();
</script>

</body>
</html>
"""


# -----------------------------
# WEBSITE ROUTES
# -----------------------------

@app.get("/", response_class=HTMLResponse)
async def home():
    return HTML


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "site": "WORLD PLAY"
    }


# -----------------------------
# GOOGLE VERIFICATION
# -----------------------------

@app.get("/google3936e98bb9e12678.html")
async def google_verification():
    file_path = base_dir / google_file

    if not file_path.exists():
        return JSONResponse(
            {"error": "Google verification file not found"},
            status_code=404
        )

    return FileResponse(file_path)


# -----------------------------
# SITEMAP
# -----------------------------

@app.get("/sitemap.xml")
async def sitemap():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
    <url>
        <loc>https://world-play.onrender.com/</loc>
    </url>
</urlset>"""

    return Response(
        content=xml,
        media_type="application/xml"
    )


# -----------------------------
# ROBOTS
# -----------------------------

@app.get("/robots.txt")
async def robots():
    content = """User-agent: *
Allow: /

Sitemap: https://world-play.onrender.com/sitemap.xml
"""

    return PlainTextResponse(content)


# -----------------------------
# SCORE API
# -----------------------------

@app.get("/api/scores")
async def scores():
    return get_scores()


# -----------------------------
# ROOM LIST
# -----------------------------

@app.get("/api/rooms")
async def list_rooms():
    async with rooms_lock:
        return {
            "rooms": list(rooms.keys())
        }


# -----------------------------
# MULTIPLAYER WEBSOCKET
# -----------------------------

@app.websocket("/ws/{room_code}")
async def game_socket(websocket: WebSocket, room_code: str):

    await websocket.accept()

    room_code = room_code.upper()
    player = "Guest"

    async with rooms_lock:

        if room_code not in rooms:
            rooms[room_code] = new_room()

        room = rooms[room_code]

        used_symbols = [
            info["symbol"]
            for info in room["connections"].values()
        ]

        if "X" not in used_symbols:
            symbol = "X"
        elif "O" not in used_symbols:
            symbol = "O"
        else:
            symbol = ""

        room["connections"][websocket] = {
            "player": player,
            "symbol": symbol
        }

    try:

        while True:

            raw = await websocket.receive_text()

            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue

            message_type = data.get("type")

            # JOIN ROOM

            if message_type == "join":

                player = str(
                    data.get("player", "Guest")
                )[:20].strip() or "Guest"

                async with rooms_lock:
                    room = rooms.get(room_code)

                    if not room:
                        continue

                    room["connections"][websocket]["player"] = player

                await websocket.send_text(json.dumps({
                    "type": "info",
                    "message": "Welcome " + player
                }))

                await send_state(room_code)

            # MAKE A MOVE

            elif message_type == "move":

                index = data.get("index")

                if not isinstance(index, int):
                    continue

                if not 0 <= index <= 8:
                    continue

                winner = None
                winner_name = None

                async with rooms_lock:

                    room = rooms.get(room_code)

                    if not room:
                        continue

                    info = room["connections"].get(websocket)

                    if not info or not info["symbol"]:
                        continue

                    symbol = info["symbol"]

                    if room["finished"]:
                        continue

                    if room["turn"] != symbol:
                        continue

                    if room["board"][index]:
                        continue

                    room["board"][index] = symbol

                    winner = check_winner(room["board"])

                    if winner:
                        room["finished"] = True

                        if winner != "draw":
                            for connection_info in room["connections"].values():
                                if connection_info["symbol"] == winner:
                                    winner_name = connection_info["player"]
                                    break

                    else:
                        room["turn"] = (
                            "O" if symbol == "X" else "X"
                        )

                if winner and winner != "draw" and winner_name:
                    add_points(winner_name, 10)

                await send_state(room_code, winner)

            # RESET GAME

            elif message_type == "reset":

                async with rooms_lock:

                    room = rooms.get(room_code)

                    if not room:
                        continue

                    info = room["connections"].get(websocket)

                    if not info or not info["symbol"]:
                        continue

                    room["board"] = [""] * 9
                    room["turn"] = "X"
                    room["finished"] = False

                await send_state(room_code)

            # CHAT

            elif message_type == "chat":

                message = str(
                    data.get("message", "")
                )[:300].strip()

                if message:
                    await send_chat(
                        room_code,
                        player,
                        message
                    )

    except WebSocketDisconnect:
        pass

    finally:

        async with rooms_lock:

            room = rooms.get(room_code)

            if room:
                room["connections"].pop(websocket, None)

                if not room["connections"]:
                    rooms.pop(room_code, None)
