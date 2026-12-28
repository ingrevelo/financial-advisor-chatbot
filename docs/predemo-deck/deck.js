// Draws the data graphics and handles scaling and present mode.
(function () {
  // Fiscal years with a report, per ticker (data/companies.json).
  const COVERAGE = {
    AAPL: "9012", ADBE: "9012", ADI: "8901", ADSK: "9012", AMAT: "9012", AMD: "9012", AMZN: "78901", ASML: "89012",
    ATVI: "9012", AVGO: "67890", BIDU: "67890", BKNG: "67890", CRWD: "90", CSCO: "67890", CTSH: "8901", DBX: "890",
    DDOG: "901", DOCU: "901", EA: "8901", EBAY: "8901", ERIC: "89012", ETSY: "7890", FB: "8901", FTNT: "8901",
    GRMN: "8901", INTC: "8901", INTU: "7891", JD: "67890", LOGI: "8901", LRCX: "8901", MDB: "8901", MELI: "67890",
    MSFT: "901", NTAP: "9012", NVDA: "9012", NXPI: "67890", OKTA: "9012", PEGA: "67890", PYPL: "67890",
    QCOM: "78901", ROKU: "8901", SPLK: "9012", STX: "8901", TEAM: "78901", TSLA: "67890", TTWO: "7890",
    TXN: "8901", WDC: "8901", ZM: "01",
  };
  // One digit per year: 6-9 are 2016-2019, 0-2 are 2020-2022.
  const YEARS = [["2016", "6"], ["2017", "7"], ["2018", "8"], ["2019", "9"], ["2020", "0"], ["2021", "1"], ["2022", "2"]];

  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  };

  const matrix = document.getElementById("matrix");
  const tickers = Object.keys(COVERAGE);
  for (const [year, digit] of YEARS) {
    matrix.append(el("span", "yr", year));
    for (const t of tickers) {
      const has = COVERAGE[t].includes(digit);
      matrix.append(el("i", has ? (t === "AAPL" && year === "2022" ? "on hi" : "on") : ""));
    }
    matrix.append(el("span", "sum", tickers.filter((t) => COVERAGE[t].includes(digit)).length));
  }
  matrix.append(el("span"));
  for (const t of tickers) matrix.append(el("span", t === "AAPL" ? "tk hi" : "tk", t));

  for (const waffle of document.querySelectorAll(".waffle")) {
    const classes = ["ok", "part", "bad", "no"];
    waffle.dataset.counts.split(",").forEach((count, i) => {
      for (let n = 0; n < Number(count); n += 1) waffle.append(el("i", classes[i]));
    });
  }

  // Judge score by company: [selected, question alone].
  const SCORES = [
    ["Apple", 100, 100], ["Adobe", 100, 100], ["Cisco", 95, 60], ["Intel", 100, 100], ["Microsoft", 83, 67],
    ["NetApp", 70, 20], ["NVIDIA", 100, 100], ["Pega", 88, 13], ["Qualcomm", 100, 83],
  ];
  const chart = document.getElementById("bycompany");
  for (const [name, selected, alone] of SCORES) {
    const column = el("div", "co");
    const pair = el("div", "pair");
    for (const value of [selected, alone]) {
      const bar = el("i");
      bar.style.height = `${value}%`;
      bar.append(el("b", "", value));
      pair.append(bar);
    }
    column.append(pair, el("span", "nm", name));
    chart.append(column);
  }

  const frames = [...document.querySelectorAll(".frame")];
  const notes = [...document.querySelectorAll(".notes")];
  const hud = document.getElementById("hud");
  let current = 0;
  let started = null;

  const fit = () => {
    const present = document.body.classList.contains("present");
    const k = present
      ? Math.min(innerWidth / 1920, innerHeight / 1080)
      : Math.min(1, (document.documentElement.clientWidth - (location.search.includes("shot") ? 0 : 40)) / 1920);
    document.body.style.setProperty("--k", k);
  };

  const clock = (seconds) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;

  const paintHud = () => {
    if (hud.hidden) return;
    const note = notes[current];
    const planned = notes.slice(0, current + 1).reduce((sum, n) => sum + Number(n.dataset.sec), 0);
    const elapsed = started ? (Date.now() - started) / 1000 : 0;
    document.getElementById("hud-note").textContent = note.textContent;
    document.getElementById("hud-meta").textContent =
      `${current + 1}/${frames.length}  ${note.dataset.who}, ${note.dataset.sec} s  |  elapsed ${clock(elapsed)}, plan ${clock(planned)}`;
  };

  const show = (index) => {
    current = Math.max(0, Math.min(frames.length - 1, index));
    frames.forEach((f, i) => f.classList.toggle("current", i === current));
    paintHud();
  };

  const present = (on) => {
    document.body.classList.toggle("present", on);
    if (on) {
      started = started || Date.now();
      show(current);
    } else {
      hud.hidden = true;
      started = null;
      frames[current].scrollIntoView();
    }
    fit();
  };

  addEventListener("keydown", (event) => {
    const presenting = document.body.classList.contains("present");
    if (event.key === "f" || event.key === "F") {
      present(true);
      document.documentElement.requestFullscreen?.().catch(() => {});
    } else if (event.key === "Escape") {
      present(false);
    } else if (event.key === "n" || event.key === "N") {
      if (!presenting) return;
      hud.hidden = !hud.hidden;
      paintHud();
    } else if (presenting && ["ArrowRight", "ArrowDown", "PageDown", " "].includes(event.key)) {
      event.preventDefault();
      show(current + 1);
    } else if (presenting && ["ArrowLeft", "ArrowUp", "PageUp"].includes(event.key)) {
      event.preventDefault();
      show(current - 1);
    } else if (presenting && event.key === "Home") {
      show(0);
    } else if (presenting && event.key === "End") {
      show(frames.length - 1);
    }
  });
  frames.forEach((frame, i) => frame.addEventListener("dblclick", () => { current = i; present(true); }));
  addEventListener("resize", fit);
  addEventListener("fullscreenchange", fit);
  setInterval(paintHud, 1000);
  fit();
})();
