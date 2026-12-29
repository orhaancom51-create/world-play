
import os
import json
import sqlite3
import asyncio
import secrets
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse


base_dir = Path(__file__).resolve().parent
db_path = os.environ.get("DATABASE_PATH", str(base_dir / "world_play.db"))

rooms = {}
rooms_lock = asyncio.Lock()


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


def new_room():
    return {
        "board": [""] * 9,
        "turn": "X",
        "players": {},
        "connections": {},
        "finished": False
    }


def check_winner(board):
    lines = [
        (0, 1, 2), (3, 4, 5), (6, 7, 8),
        (0, 3, 6), (1, 4, 7), (2, 5, 8),
        (0, 4, 8), (2, 4, 6)
    ]

    for a, b, c in lines:
        if board[a] and board[a] == board[b] == board[c]:
            return board[a]

    if all(board):
        return "draw"

    return None


async def send_room(room_code, data):
    room = rooms.get(room_code)

    if not room:
        return

    message = json.dumps(data)
    disconnected = []

    for connection in list(room["connections"]):
        try:
            await connection.send_text(message)
        except Exception:
            disconnected.append(connection)

    for connection in disconnected:
        room["connections"].pop(connection, None)


@asynccontextmanager
async def lifespan(app):
    init_db()
    yield


app = FastAPI(
    title="WORLD PLAY",
    lifespan=lifespan
)


HTML = r"""
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="description" content="WORLD PLAY - Play free online games and compete with players around the world.">
<meta name="theme-color" content="#10172a">
<title>WORLD PLAY - Global Games</title>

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
    padding: 25px 10px;
    background: #182440;
}

header h1 {
    color: #43d9ff;
    margin: 5px;
    font-size: 34px;
}

header p {
    color: #cbd5e1;
}

main {
    width: 95%;
    max-width: 700px;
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
    height: 130px;
    overflow-y: auto;
    background: #10172a;
    padding: 10px;
    text-align: left;
    border-radius: 8px;
    margin: 10px 0;
}

#scores {
    text-align: left;
    line-height: 2;
}

footer {
    padding: 25px;
    color: #aab8cf;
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
let currentRoom = "";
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

    currentRoom = code;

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
            } else {
                statusText.textContent =
                    "You are " + mySymbol +
                    " | Turn: " + data.turn;
            }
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


@app.get("/", response_class=HTMLResponse)
async def home():
    return HTML


@app.get("/google3936e98bb9e12678.html")
async def google_verification():
    file_path = base_dir / "google3936e98bb9e12678.html"

    if not file_path.exists():
        return JSONResponse(
            {"error": "Google verification file not found"},
            status_code=404
        )

    return FileResponse(file_path)


@app.get("/health")
async def health():
    return {"status": "ok", "site": "WORLD PLAY"}


@app.get("/api/scores")
async def scores():
    return get_scores()


@app.get("/api/rooms")
async def list_rooms():
    async with rooms_lock:
        return {
            "rooms": list(rooms.keys())
        }


@app.websocket("/ws/{room_code}")
async def game_socket(websocket: WebSocket, room_code: str):
    await websocket.accept()

    room_code = room_code.upper()
    player = "Guest"
    symbol = ""

    async with rooms_lock:
        if room_code not in rooms:
            rooms[room_code] = new_room()

        room = rooms[room_code]

        if len(room["players"]) < 2:
            symbol = "X" if "X" not in room["players"].values() else "O"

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

            if message_type == "join":
                player = str(data.get("player", "Guest"))[:20]
                player = player.strip() or "Guest"

                async with rooms_lock:
                    room = rooms[room_code]
                    room["connections"][websocket]["player"] = player

                    if symbol:
                        room["players"][player] = symbol

                await websocket.send_text(json.dumps({
                    "type": "info",
                    "message": "Welcome " + player
                }))

                await send_room(room_code, {
                    "type": "state",
                    "board": rooms[room_code]["board"],
                    "turn": rooms[room_code]["turn"],
                    "symbol": symbol,
                    "winner": None
                })

            elif message_type == "move":
                index = data.get("index")

                if not isinstance(index, int) or not 0 <= index <= 8:
                    continue

                room = rooms.get(room_code)

                if not room or not symbol:
                    continue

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
                        winner_name = next(
                            (
                                name for name, player_symbol
                                in room["players"].items()
                                if player_symbol == winner
                            ),
                            "Player"
                        )
                        add_points(winner_name, 10)

                else:
                    room["turn"] = "O" if symbol == "X" else "X"

                await send_room(room_code, {
                    "type": "state",
                    "board": room["board"],
                    "turn": room["turn"],
                    "winner": winner,
                    "symbol": ""
                })

            elif message_type == "reset":
                room = rooms.get(room_code)

                if room and symbol:
                    room["board"] = [""] * 9
                    room["turn"] = "X"
                    room["finished"] = False

                    await send_room(room_code, {
                        "type": "state",
                        "board": room["board"],
                        "turn": "X",
                        "winner": None,
                        "symbol": ""
                    })

            elif message_type == "chat":
                text = str(data.get("message", ""))[:300].strip()

                if text:
                    await send_room(room_code, {
                        "type": "chat",
                        "player": player,
                        "message": text
                    })

    except WebSocketDisconnect:
        pass

    finally:
        async with rooms_lock:
            room = rooms.get(room_code)

            if room:
                room["connections"].pop(websocket, None)

                if symbol:
                    if room["players"].get(player) == symbol:
                        room["players"].pop(player, None)

                if not room["connections"]:
                    rooms.pop(room_code, None)
