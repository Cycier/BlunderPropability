// Stage page. The server sends a complete snapshot on every change (server-sent events);
// this file only draws the latest one. Names and other text from Lichess are always inserted
// with textContent, never as HTML.

import { Chessground } from "/static/vendor/chessground/chessground.min.js";

const START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";
const SVG_NS = "http://www.w3.org/2000/svg";
const COLORS = ["white", "black"];

const $ = (selector) => document.querySelector(selector);

const view = {
  snapshot: null,
  clockOffset: 0,       // server time minus this browser's time, in ms
  fullScale: false,     // Z key: bars and chart go to 100% instead of 50%
  tableOpen: false,
  hoverMove: null,
  boardKey: null,
};

const ground = Chessground($("#board"), {
  fen: START_FEN,
  viewOnly: true,
  coordinates: false,
  animation: { enabled: true, duration: 220 },
  highlight: { lastMove: true, check: true },
  drawable: { enabled: false },
});

// ---- helpers ------------------------------------------------------------------------------

function percent(value) {
  if (value === null || value === undefined) return "–";
  if (value > 0 && value < 0.005) return "<1%";
  return `${Math.round(value * 100)}%`;
}

function clockText(ms) {
  ms = Math.max(0, ms);
  if (ms < 10000) return `0:0${Math.floor(ms / 1000)}.${Math.floor((ms % 1000) / 100)}`;
  const total = Math.floor(ms / 1000);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

function rem() {
  return parseFloat(getComputedStyle(document.documentElement).fontSize);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function svgEl(tag, attributes, parent) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [name, value] of Object.entries(attributes || {})) node.setAttribute(name, value);
  if (parent) parent.appendChild(node);
  return node;
}

function latestPrediction(game, color) {
  for (let index = game.predictions.length - 1; index >= 0; index -= 1) {
    if (game.predictions[index].color === color) return game.predictions[index];
  }
  return null;
}

function scaleMax(game) {
  if (view.fullScale) return 1;
  const highest = game ? Math.max(0, ...game.predictions.map((p) => p.p)) : 0;
  return highest > 0.5 ? 1 : 0.5;   // widen on its own if a value would not fit
}

function isLive(game) {
  return Boolean(game) && !game.over && !game.stopped;
}

// ---- drawing ------------------------------------------------------------------------------

function render() {
  const snapshot = view.snapshot;
  if (!snapshot) return;
  const game = snapshot.game;
  renderStatus(snapshot);
  renderBoard(game);
  for (const color of COLORS) renderPlayer(snapshot, color);
  renderLegend(game);
  renderChart();
  renderTable(game);
  renderSummary(game);
  renderCaption(snapshot);
  renderSetupStatus(snapshot);
  tickClocks();
}

function renderStatus(snapshot) {
  const game = snapshot.game;
  const connection = snapshot.connection || {};
  let kind = "idle";
  let text = "Not connected to Lichess. Press S";
  if (game) {
    if (game.over || game.stopped) {
      kind = "done";
      text = game.resultText || "Game over";
    } else if (snapshot.feed === "reconnecting") {
      kind = "warning";
      text = "Connection lost. Reconnecting to Lichess";
    } else if (snapshot.feed === "lost") {
      kind = "error";
      text = "Not following this game any more";
    } else if (game.source === "replay") {
      kind = "live";
      text = "Replay of a recorded game";
    } else if (game.source === "lichess-delayed") {
      kind = "warning";
      text = "Lichess, 3 moves behind";
    } else {
      kind = "live";
      text = "Live on Lichess";
    }
  } else if (connection.state === "connected") {
    text = `Connected as ${connection.user}. Waiting for a game`;
  } else if (connection.state === "connecting" || connection.state === "reconnecting") {
    kind = "warning";
    text = connection.message || "Connecting to Lichess";
  } else if (connection.state === "error") {
    kind = "error";
    text = connection.message || "Lichess connection failed";
  }
  $("#status").dataset.kind = kind;
  $("#status-text").textContent = text;

  const facts = [];
  if (game) {
    facts.push(game.scoredAs ? `${game.timeControl} game, scored as ${game.scoredAs}` : `${game.timeControl} game`);
  }
  if (snapshot.model.standIn) facts.push("stand-in model");
  $("#game-facts").textContent = facts.join(" · ");

  const notice = $("#notice");
  notice.hidden = !snapshot.notice;
  notice.textContent = snapshot.notice || "";
}

function renderBoard(game) {
  const fen = game ? game.fen : START_FEN;
  const key = `${fen}|${game ? game.lastMove : ""}`;
  if (key === view.boardKey) return;
  view.boardKey = key;
  const lastMove = game && game.lastMove ? [game.lastMove.slice(0, 2), game.lastMove.slice(2, 4)] : undefined;
  ground.set({
    fen,
    turnColor: game ? game.turn : "white",
    lastMove,
    check: Boolean(game && game.check),
  });
}

function renderPlayer(snapshot, color) {
  const game = snapshot.game;
  const card = $(`#player-${color}`);
  const info = game ? game[color] : null;
  const fallback = color === "white" ? "White" : "Black";

  card.querySelector(".player-name").textContent = info ? info.name : fallback;
  let rating = "";
  if (info && info.rating) rating = `${info.title ? info.title + " " : ""}${info.rating}${info.provisional ? "?" : ""}`;
  card.querySelector(".player-rating").textContent = rating;

  const live = isLive(game);
  const catchingUp = live && game.catchingUp.includes(color);
  // While the dashboard is catching up after a gap, an old value would mislead: show none.
  const prediction = game && !catchingUp ? latestPrediction(game, color) : null;
  const toMove = live && game.turn === color;
  // The bar of the player to move is current only if it belongs to the move about to be played.
  const current = Boolean(prediction) && prediction.ply === game.ply + 1;
  card.classList.toggle("to-move", toMove);
  card.classList.toggle("held", live && !toMove && Boolean(prediction));
  card.classList.toggle("pending", toMove && Boolean(prediction) && !current);
  let turnText = "";
  if (catchingUp) turnText = "catching up after joining";
  else if (toMove) turnText = "to move";
  else if (live && prediction) turnText = "risk on last move";
  card.querySelector(".player-turn").textContent = turnText;

  const max = scaleMax(game);
  const baseRate = snapshot.model.baseRate;
  const fill = card.querySelector(".risk-fill");
  fill.style.width = prediction ? `${Math.min(100, (prediction.p / max) * 100)}%` : "0%";
  card.querySelector(".risk-value").textContent = prediction ? percent(prediction.p) : "–";
  card.querySelector(".risk-track").setAttribute("aria-label",
    prediction ? `Blunder risk ${percent(prediction.p)}` : "Blunder risk not available yet");

  const averageAt = `${(baseRate / max) * 100}%`;
  card.querySelector(".risk-average").style.left = averageAt;
  const averageLabel = card.querySelector(".risk-average-label");
  averageLabel.style.left = averageAt;
  averageLabel.textContent = `average ${percent(baseRate)}`;
  card.querySelector(".risk-max").textContent = percent(max);
}

function tickClocks() {
  const game = view.snapshot && view.snapshot.game;
  for (const color of COLORS) {
    const card = $(`#player-${color}`);
    const clock = card.querySelector(".player-clock");
    if (!game) {
      clock.textContent = "";
      card.classList.remove("clock-running");
      continue;
    }
    let ms = game.clock[color];
    const running = game.clock.running === color;
    if (running) ms -= Date.now() + view.clockOffset - game.clock.asOf;
    clock.textContent = clockText(ms);
    card.classList.toggle("clock-running", running);
  }
}

function renderLegend(game) {
  const legend = $("#legend");
  legend.replaceChildren();
  for (const color of COLORS) {
    const item = el("span", "legend-item");
    const key = el("span", "legend-line");
    key.style.setProperty("--key-color", `var(--${color}-player)`);
    item.append(key, el("span", "legend-name", game ? game[color].name : color === "white" ? "White" : "Black"));
    legend.append(item);
  }
  if (game && game.summary) {
    const item = el("span", "legend-item");
    item.append(el("span", "legend-dot"), el("span", "", "blunder"));
    legend.append(item);
  }
}

function seriesPoints(game, color) {
  return game.predictions.filter((p) => p.color === color);
}

function renderChart() {
  const container = $("#chart");
  const snapshot = view.snapshot;
  if (!snapshot || container.hidden) return;
  const game = snapshot.game;
  const box = container.getBoundingClientRect();
  if (box.width < 50 || box.height < 50) return;

  const unit = rem();
  const max = scaleMax(game);
  const baseRate = snapshot.model.baseRate;
  const lastMoveNumber = game && game.predictions.length
    ? Math.max(...game.predictions.map((p) => p.moveNumber)) : 0;
  const xMax = Math.max(20, Math.ceil(lastMoveNumber / 10) * 10);

  const margin = { left: 3.1 * unit, right: 9.5 * unit, top: 0.8 * unit, bottom: 2.3 * unit };
  const plotWidth = box.width - margin.left - margin.right;
  const plotHeight = box.height - margin.top - margin.bottom;
  const x = (move) => margin.left + ((move - 1) / (xMax - 1)) * plotWidth;
  const y = (p) => margin.top + plotHeight * (1 - Math.min(p, max) / max);

  const svg = svgEl("svg", { viewBox: `0 0 ${box.width} ${box.height}`, role: "img",
    "aria-label": "Line chart of each player's blunder risk before every move" });

  // grid, axes and tick labels (recessive)
  const yTicks = max === 1 ? [0, 0.2, 0.4, 0.6, 0.8, 1] : [0, 0.1, 0.2, 0.3, 0.4, 0.5];
  for (const tick of yTicks) {
    svgEl("line", { class: tick === 0 ? "baseline" : "gridline", x1: margin.left, x2: margin.left + plotWidth,
      y1: y(tick), y2: y(tick) }, svg);
    const label = svgEl("text", { class: "tick-label", x: margin.left - 0.5 * unit, y: y(tick) + 0.3 * unit,
      "text-anchor": "end" }, svg);
    label.textContent = `${Math.round(tick * 100)}%`;
  }
  const xStep = xMax > 60 ? 10 : 5;
  for (let move = xStep; move <= xMax; move += xStep) {
    const label = svgEl("text", { class: "tick-label", x: x(move), y: margin.top + plotHeight + 1.3 * unit,
      "text-anchor": "middle" }, svg);
    label.textContent = String(move);
  }
  const axisTitle = svgEl("text", { class: "axis-title", x: margin.left, y: margin.top + plotHeight + 1.3 * unit,
    "text-anchor": "start" }, svg);
  axisTitle.textContent = "move 1";

  // the average blunder rate, as a reference
  svgEl("line", { class: "average-line", x1: margin.left, x2: margin.left + plotWidth,
    y1: y(baseRate), y2: y(baseRate) }, svg);
  const averageLabel = svgEl("text", { class: "average-label", x: margin.left + plotWidth + 0.5 * unit,
    y: y(baseRate) + 0.3 * unit }, svg);
  averageLabel.textContent = `average ${percent(baseRate)}`;

  if (!game || game.predictions.length === 0) {
    const empty = svgEl("text", { class: "empty", x: margin.left + plotWidth / 2, y: margin.top + plotHeight / 2,
      "text-anchor": "middle" }, svg);
    empty.textContent = "The lines start with the first move";
    container.replaceChildren(svg);
    return;
  }

  const ends = {};
  for (const color of COLORS) {
    const points = seriesPoints(game, color);
    if (points.length === 0) continue;
    // A new sub-path starts wherever a move of this player has no prediction, so a gap stays a gap.
    const path = points.map((p, index) => {
      const joined = index > 0 && p.moveNumber === points[index - 1].moveNumber + 1;
      return `${joined ? "L" : "M"}${x(p.moveNumber).toFixed(1)},${y(p.p).toFixed(1)}`;
    }).join("");
    svgEl("path", { class: `series-line series-${color}`, d: path }, svg);
    // a prediction with no neighbour on either side would be an invisible zero-length line
    points.forEach((p, index) => {
      const before = index > 0 && p.moveNumber === points[index - 1].moveNumber + 1;
      const after = index < points.length - 1 && points[index + 1].moveNumber === p.moveNumber + 1;
      if (!before && !after && points.length > 1) {
        svgEl("circle", { class: `marker series-${color}`, cx: x(p.moveNumber), cy: y(p.p), r: 0.2 * unit }, svg);
      }
    });

    // blunders are only marked once the summary is shown
    if (game.summary) {
      for (const p of points) {
        if (game.verdicts[String(p.ply)] === 1) {
          svgEl("circle", { class: `marker series-${color}`, cx: x(p.moveNumber), cy: y(p.p), r: 0.3 * unit }, svg);
        }
      }
    }
    const last = points[points.length - 1];
    ends[color] = { x: x(last.moveNumber), y: y(last.p) };
    if (!game.summary) {
      svgEl("circle", { class: `marker series-${color}`, cx: ends[color].x, cy: ends[color].y, r: 0.32 * unit }, svg);
    }
  }

  // direct labels at the line ends, unless they would collide with each other or the average label
  const labelled = COLORS.filter((color) => ends[color]);
  const tooClose = (a, b) => Math.abs(a - b) < 1.15 * unit;
  const collide = labelled.length === 2 && tooClose(ends.white.y, ends.black.y);
  if (!collide) {
    for (const color of labelled) {
      if (tooClose(ends[color].y, y(baseRate)) && ends[color].x > margin.left + plotWidth - 6 * unit) continue;
      const name = game[color].name;
      const label = svgEl("text", { class: "end-label", x: ends[color].x + 0.7 * unit, y: ends[color].y + 0.32 * unit }, svg);
      label.textContent = name.length > 14 ? `${name.slice(0, 13)}…` : name;
    }
  }

  // hover: a crosshair that snaps to the nearest move, and one tooltip for both players
  const crosshair = svgEl("line", { class: "crosshair", y1: margin.top, y2: margin.top + plotHeight, visibility: "hidden" }, svg);
  const tooltip = el("div", "tooltip");
  tooltip.hidden = true;

  const showHover = (move) => {
    const rows = COLORS.map((color) => [color, seriesPoints(game, color).find((p) => p.moveNumber === move)])
      .filter(([, point]) => point);
    if (rows.length === 0) {
      crosshair.setAttribute("visibility", "hidden");
      tooltip.hidden = true;
      return;
    }
    crosshair.setAttribute("x1", x(move));
    crosshair.setAttribute("x2", x(move));
    crosshair.setAttribute("visibility", "visible");
    tooltip.replaceChildren(el("div", "tooltip-title", `Move ${move}`));
    for (const [color, point] of rows) {
      const row = el("div", "tooltip-row");
      const key = el("span", "tooltip-key");
      key.style.setProperty("--key-color", `var(--${color}-player)`);
      let name = game[color].name;
      if (point.san) name += `, played ${point.san}`;
      if (game.summary && game.verdicts[String(point.ply)] === 1) name += " (blunder)";
      row.append(key, el("span", "tooltip-value", percent(point.p)), el("span", "tooltip-name", name));
      tooltip.append(row);
    }
    tooltip.hidden = false;
    const left = x(move) + 0.8 * unit;
    tooltip.style.left = `${left}px`;
    tooltip.style.right = "auto";
    if (left + tooltip.offsetWidth > box.width) {
      tooltip.style.left = "auto";
      tooltip.style.right = `${box.width - x(move) + 0.8 * unit}px`;
    }
  };

  const overlay = svgEl("rect", { x: margin.left, y: margin.top, width: plotWidth, height: plotHeight,
    fill: "transparent" }, svg);
  overlay.addEventListener("pointermove", (event) => {
    const offset = event.clientX - container.getBoundingClientRect().left;
    const move = Math.round(((offset - margin.left) / plotWidth) * (xMax - 1) + 1);
    view.hoverMove = Math.min(Math.max(move, 1), lastMoveNumber);
    showHover(view.hoverMove);
  });
  overlay.addEventListener("pointerleave", () => {
    view.hoverMove = null;
    crosshair.setAttribute("visibility", "hidden");
    tooltip.hidden = true;
  });

  container.replaceChildren(svg, tooltip);
  if (view.hoverMove !== null) showHover(view.hoverMove);
}

function renderTable(game) {
  const holder = $("#table-view");
  $("#chart").hidden = view.tableOpen;
  holder.hidden = !view.tableOpen;
  $("#toggle-table").textContent = view.tableOpen ? "Chart" : "Table";
  if (!view.tableOpen) return;

  const table = el("table");
  const head = el("tr");
  head.append(el("th", "", "Move"), el("th", "", game ? game.white.name : "White"), el("th", "", game ? game.black.name : "Black"));
  table.append(head);
  if (game) {
    const byMove = new Map();
    for (const p of game.predictions) {
      if (!byMove.has(p.moveNumber)) byMove.set(p.moveNumber, {});
      byMove.get(p.moveNumber)[p.color] = p;
    }
    const cell = (p) => {
      if (!p) return "";
      const blunder = game.summary && game.verdicts[String(p.ply)] === 1 ? " · blunder" : "";
      return `${percent(p.p)}${p.san ? ` (${p.san})` : ""}${blunder}`;
    };
    for (const [move, pair] of [...byMove.entries()].sort((a, b) => a[0] - b[0])) {
      const row = el("tr");
      row.append(el("td", "", String(move)), el("td", "", cell(pair.white)), el("td", "", cell(pair.black)));
      table.append(row);
    }
  }
  holder.replaceChildren(table);
}

function tile(label, value, unitText, note) {
  const node = el("div", "tile");
  const valueNode = el("div", "tile-value", value);
  if (unitText) {
    valueNode.append(" ", el("small", "", unitText));
  }
  node.append(el("div", "tile-label", label), valueNode);
  if (note) node.append(el("div", "tile-note", note));
  return node;
}

function renderSummary(game) {
  const section = $("#summary");
  const summary = game && game.summary;
  section.hidden = !summary;
  if (!summary) return;

  const head = el("div", "summary-head");
  head.append(el("h2", "summary-title", game.resultText || "Game over"),
    el("span", "summary-note", "Blunder: a move that loses more than 2 pawns (Stockfish)"));

  const tiles = el("div", "tiles");
  const players = summary.players;
  tiles.append(
    tile("Blunders played", String(summary.blunders), `of ${summary.moves} moves`,
      `${game.white.name} ${players.white.blunders} · ${game.black.name} ${players.black.blunders}`),
    tile("Blunders expected", summary.expectedBlunders.toFixed(1), "",
      "the model's predicted risks, added up"),
    tile("Risk before blunders", percent(summary.meanRiskBeforeBlunders), "",
      `${percent(summary.meanRiskBeforeOtherMoves)} before all other moves`),
    tile(`${summary.topK} riskiest moves`, String(summary.topKBlunders), "were blunders",
      summary.topKByChance === null ? "" : `${summary.topKByChance.toFixed(1)} expected by chance`),
  );
  section.replaceChildren(head, tiles);
}

function renderCaption(snapshot) {
  const caption = $("#caption");
  const game = snapshot.game;
  caption.replaceChildren();
  if (!game) {
    const connected = snapshot.connection && snapshot.connection.state === "connected";
    caption.append(connected
      ? "Start a 3+0 game on Lichess by challenging your opponent directly (“Challenge a friend”). It appears here the moment it starts."
      : "Press S to connect a Lichess account or to replay a recorded game.");
    return;
  }
  caption.append(el("strong", "", "How to read it. "),
    "Each bar is the model's probability that the player's next move is a blunder: a move that loses more than "
    + "2 pawns of Stockfish evaluation. It is computed before the move is played, from the position, the clocks "
    + "and the ratings.");
}

function renderSetupStatus(snapshot) {
  const connection = snapshot.connection || {};
  const text = connection.state === "connected"
    ? `Connected as ${connection.user}.`
    : connection.message || "Not connected.";
  $("#setup-connection").textContent = text;
}

// ---- server connection ----------------------------------------------------------------------

function connect() {
  const events = new EventSource("/events");
  events.onmessage = (message) => {
    const snapshot = JSON.parse(message.data);
    view.snapshot = snapshot;
    view.clockOffset = snapshot.serverTime - Date.now();
    render();
  };
  events.onerror = () => {
    $("#status").dataset.kind = "error";
    $("#status-text").textContent = "Dashboard server not reachable";
  };
}

async function call(method, path, body) {
  const response = await fetch(path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : `The request was not accepted (${response.status}).`);
  }
  return data;
}

function setupMessage(text, isError) {
  const node = $("#setup-message");
  node.textContent = text;
  node.classList.toggle("error", Boolean(isError));
}

async function run(action, successText) {
  try {
    const result = await action();
    setupMessage(typeof successText === "function" ? successText(result) : successText, false);
  } catch (error) {
    setupMessage(error.message, true);
  }
}

async function openSetup() {
  setupMessage("", false);
  const select = $("#replay-select");
  select.replaceChildren();
  try {
    const { replays } = await call("GET", "/api/replays");
    for (const name of replays) select.append(new Option(name, name));
  } catch (error) {
    setupMessage(error.message, true);
  }
  const game = view.snapshot && view.snapshot.game;
  if (game) {
    COLORS.forEach((color, index) => {
      const field = $(`#name-player-${index + 1}`);
      if (!field.value) field.value = game[color].lichessName;
    });
  }
  if (!$("#setup").open) $("#setup").showModal();
}

function stopDemo() {
  return call("POST", "/api/stop");
}

function resumeDemo() {
  return call("POST", "/api/resume");
}

function wireControls() {
  $("#open-setup").addEventListener("click", openSetup);
  $("#toggle-table").addEventListener("click", () => { view.tableOpen = !view.tableOpen; render(); });

  $("#token-save").addEventListener("click", () => run(async () => {
    const result = await call("POST", "/api/token", { token: $("#token-input").value });
    $("#token-input").value = "";
    return result;
  }, (result) => `Connected as ${result.username}.`));
  $("#token-forget").addEventListener("click", () => run(() => call("DELETE", "/api/token"), "Token removed."));
  $("#follow-go").addEventListener("click", () => run(
    () => call("POST", "/api/follow", { game: $("#follow-input").value }), "Following that game."));
  $("#replay-go").addEventListener("click", () => run(async () => {
    await call("POST", "/api/replay", { name: $("#replay-select").value, speed: Number($("#replay-speed").value) });
    $("#setup").close();
  }, ""));
  $("#names-apply").addEventListener("click", () => run(() => call("POST", "/api/names", {
    names: [1, 2].map((row) => ({ player: $(`#name-player-${row}`).value, shown: $(`#name-shown-${row}`).value })),
  }), "Names updated."));
  $("#stop-game").addEventListener("click", () => run(async () => {
    await stopDemo();
    $("#setup").close();
  }, ""));
  $("#resume-game").addEventListener("click", () => run(async () => {
    await resumeDemo();
    $("#setup").close();
  }, ""));
  $("#clear-stage").addEventListener("click", () => {
    const game = view.snapshot && view.snapshot.game;
    if (isLive(game) && !window.confirm("A game is live. Clear the stage anyway?")) return;
    run(() => call("POST", "/api/clear"), "Stage cleared.");
  });

  document.addEventListener("keydown", (event) => {
    const typing = ["INPUT", "SELECT", "TEXTAREA"].includes(event.target.tagName);
    if (typing || event.metaKey || event.ctrlKey || event.altKey || $("#setup").open) return;
    const key = event.key.toLowerCase();
    // Stopping and resuming need Shift, so a slip of the finger cannot end the live view.
    if (event.shiftKey) {
      if (key === "e") stopDemo().catch(() => {});
      else if (key === "r") resumeDemo().catch(() => {});
      return;
    }
    if (key === "s") openSetup();
    else if (key === "z") { view.fullScale = !view.fullScale; render(); }
    else if (key === "t") { view.tableOpen = !view.tableOpen; render(); }
    else if (key === "d") {
      const root = document.documentElement;
      root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark";
      render();
    } else if (key === "f") {
      if (document.fullscreenElement) document.exitFullscreen();
      else document.documentElement.requestFullscreen().catch(() => {});
    }
  });
}

new ResizeObserver(() => { renderChart(); ground.redrawAll(); }).observe($("#chart"));
window.addEventListener("resize", () => ground.redrawAll());
setInterval(tickClocks, 100);
wireControls();
connect();
