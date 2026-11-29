// Draws the Plotly figures embedded as JSON and keeps them in step with the
// page theme. No build step; Plotly itself is served from the plotly wheel.
(function () {
  var root = document.documentElement;
  var toggle = document.getElementById("theme-toggle");

  function isDark() {
    var t = root.dataset.theme;
    if (t === "dark") return true;
    if (t === "light") return false;
    return window.matchMedia("(prefers-color-scheme: dark)").matches;
  }

  function themeLayout() {
    var dark = isDark();
    var text = dark ? "#e6e9ed" : "#1b1f24";
    var grid = dark ? "#2d353f" : "#e3e7ec";
    return {
      "font.color": text,
      "xaxis.gridcolor": grid,
      "yaxis.gridcolor": grid,
      "xaxis.linecolor": grid,
      "yaxis.linecolor": grid,
      "hoverlabel.bgcolor": dark ? "#1a2027" : "#ffffff",
      "hoverlabel.font.color": text,
    };
  }

  var holder = document.getElementById("chart-data");
  var specs = holder ? JSON.parse(holder.textContent) : {};
  var nodes = Array.prototype.slice.call(document.querySelectorAll("[data-chart]"));

  function draw() {
    if (!window.Plotly) return;
    nodes.forEach(function (el) {
      var spec = specs[el.dataset.chart];
      if (!spec) return;
      var narrow = el.clientWidth < 520;
      var layout = Object.assign({}, spec.layout, {
        autosize: true,
        font: { family: getComputedStyle(document.body).fontFamily, size: narrow ? 11 : 12 },
        margin: Object.assign({}, spec.layout.margin, narrow ? { l: 52, r: 8 } : {}),
      });
      var cfg = { responsive: true, displaylogo: false, displayModeBar: false };
      window.Plotly.react(el, spec.data, layout, cfg).then(function () {
        window.Plotly.relayout(el, themeLayout());
      });
    });
  }

  function setTheme(value) {
    root.dataset.theme = value;
    try { localStorage.setItem("hm-theme", value); } catch (e) {}
    draw();
  }

  if (toggle) {
    toggle.addEventListener("click", function () {
      setTheme(isDark() ? "light" : "dark");
    });
  }
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", draw);
  var timer;
  window.addEventListener("resize", function () {
    clearTimeout(timer);
    timer = setTimeout(draw, 200);
  });
  draw();
})();
