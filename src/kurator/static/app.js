// Keyboard shortcuts for reviewing a lineage.
document.addEventListener("keydown", (event) => {
  if (event.ctrlKey || event.metaKey || event.altKey) return;
  if (["INPUT", "SELECT", "TEXTAREA"].includes(event.target.tagName)) return;
  const target = document.querySelector(`[data-key="${event.key.toLowerCase()}"]`);
  if (!target) return;
  event.preventDefault();
  target.click();
});

// Preview pane next to the lists. The server escapes all archive content in the fragment.
(() => {
  const pane = document.getElementById("preview-pane");
  const rows = [...document.querySelectorAll("tr[data-preview]")];
  if (!pane || !rows.length) return;

  const storageKey = () => {
    const params = new URLSearchParams(location.search);
    params.delete("done");
    return `kurator-row:${location.pathname}?${params}`;
  };
  const remember = (index) => {
    try { sessionStorage.setItem(storageKey(), String(index)); } catch { /* optional convenience */ }
  };
  const remembered = () => {
    try { return parseInt(sessionStorage.getItem(storageKey()), 10); } catch { return NaN; }
  };
  const paneIsVisible = () => getComputedStyle(pane).display !== "none";

  let selected = null;
  let pending = null;

  const select = async (row, { scroll = true } = {}) => {
    if (selected) selected.classList.remove("selected");
    selected = row;
    row.classList.add("selected");
    if (scroll) row.scrollIntoView({ block: "nearest" });
    remember(rows.indexOf(row));
    if (pending) pending.abort();
    const request = new AbortController();
    pending = request;
    try {
      const response = await fetch(`/preview?h=${encodeURIComponent(row.dataset.preview)}`, { signal: request.signal });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const html = await response.text();
      if (request.signal.aborted) return;
      pane.innerHTML = html;
      pane.scrollTop = 0;
    } catch (error) {
      if (error.name === "AbortError") return;
      const message = document.createElement("p");
      message.className = "muted";
      message.textContent = "This preview could not be loaded.";
      pane.replaceChildren(message);
    }
  };

  document.addEventListener("click", (event) => {
    if (!paneIsVisible()) return;
    if (event.target.closest("a, button, input, select, form, details, summary")) return;
    const row = event.target.closest("tr[data-preview]");
    if (row) select(row);
  });

  document.addEventListener("keydown", (event) => {
    if (event.ctrlKey || event.metaKey || event.altKey || !paneIsVisible()) return;
    if (["INPUT", "SELECT", "TEXTAREA"].includes(event.target.tagName)) return;
    const step = { j: 1, ArrowDown: 1, k: -1, ArrowUp: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const next = rows[rows.indexOf(selected) + step];
    if (next) select(next);
  });

  if (paneIsVisible()) {
    const index = remembered();
    // Scrolling on load would move the decision buttons at the top out of sight.
    select(rows[Math.min(Number.isNaN(index) ? -1 : index, rows.length - 1)]
      || document.querySelector("tr[data-default]") || rows[0], { scroll: false });
  }
})();
