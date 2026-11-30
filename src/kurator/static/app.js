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
  // A row names the content to preview; any other element can give the address of its own fragment.
  const ROWS = "tr[data-preview], [data-preview-url]";
  const rows = [...document.querySelectorAll(ROWS)];
  if (!pane || !rows.length) return;

  const storageKey = () => {
    const params = new URLSearchParams(location.search);
    ["done", "aimsg", "aipair"].forEach((name) => params.delete(name)); // they report on a list, they are no other list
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
      const address = row.dataset.previewUrl || `/preview?h=${encodeURIComponent(row.dataset.preview)}`;
      const response = await fetch(address, { signal: request.signal });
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
    const row = event.target.closest(ROWS);
    if (row) select(row);
  });

  // Using a button on a card makes it the place the list returns to.
  document.addEventListener("submit", (event) => {
    const row = event.target.closest("[data-preview-url]");
    if (row) remember(rows.indexOf(row));
  }, true);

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
    const row = rows[Math.min(Number.isNaN(index) ? -1 : index, rows.length - 1)]
      || document.querySelector("tr[data-default]") || rows[0];
    // Scrolling on load would move the decision buttons at the top out of sight. A list of cards that carry
    // their own buttons is different: after a choice it returns to where the work was.
    select(row, { scroll: Boolean(row.dataset.previewUrl) && index > 0 });
  }
})();

// Marking evidence. The selection becomes offsets into the text the server decoded and escaped.
(() => {
  const textOf = (node) => (node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement);
  const offsetIn = (pre, node, at) => {
    const range = document.createRange();
    range.setStart(pre, 0);
    range.setEnd(node, at);
    return range.toString().length;
  };

  const flash = (form) => {
    form.classList.remove("flash");
    void form.offsetWidth; // restart the animation
    form.classList.add("flash");
  };
  const markForm = () => {
    const pane = document.getElementById("preview-pane");
    return (pane && pane.querySelector(".mark-form")) || document.querySelector(".mark-form");
  };

  // Key "a" jumps to the form: pick the meaning, then press the button.
  document.addEventListener("keydown", (event) => {
    if (event.key.toLowerCase() !== "a" || event.ctrlKey || event.metaKey || event.altKey) return;
    if (["INPUT", "SELECT", "TEXTAREA"].includes(event.target.tagName)) return;
    const form = markForm();
    if (!form) return;
    event.preventDefault();
    form.scrollIntoView({ block: "nearest" });
    form.elements.meaning.focus();
    flash(form);
  });

  // Leaving the text (for example to open the menu) keeps the last selection in the form.
  document.addEventListener("selectionchange", () => {
    const selection = getSelection();
    if (!selection.rangeCount || selection.isCollapsed) return;
    const range = selection.getRangeAt(0);
    const pre = textOf(range.commonAncestorContainer).closest("pre.file[data-hash]");
    const tools = pre && pre.previousElementSibling;
    const form = tools && tools.querySelector(".mark-form");
    if (!form) return;
    const picked = range.toString();
    const lead = picked.length - picked.trimStart().length;
    const marked = picked.trim();
    if (!marked) return;
    const start = offsetIn(pre, range.startContainer, range.startOffset) + lead;
    form.elements.start.value = start;
    form.elements.end.value = start + marked.length;
    form.querySelector("[data-selected]").textContent = `Selected: ${marked.length > 80 ? `${marked.slice(0, 80)}…` : marked}`;
    const button = form.querySelector("button");
    if (button.disabled) flash(form); // the first selection shows where to go next
    button.disabled = false;
  });

  // A marking made in the preview pane returns to the list the pane belongs to.
  document.addEventListener("submit", (event) => {
    const back = event.target.elements && event.target.elements.back;
    if (!back || !event.target.closest("#preview-pane")) return;
    const params = new URLSearchParams(location.search);
    params.delete("done");
    const query = params.toString();
    back.value = location.pathname + (query ? `?${query}` : "");
  });
})();

// Asking the AI about one file or one pair. The answer is a redirect with a short message in the address, and the
// view is refreshed without leaving the page. Nothing is sent before the owner confirms.
document.addEventListener("submit", async (event) => {
  const form = event.target;
  if (!form.matches || !form.matches("form[data-ask]")) return;
  event.preventDefault();
  if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) return;
  const note = form.parentElement.querySelector("[data-ask-note]");
  const button = form.querySelector("button");
  button.disabled = true;
  note.textContent = "Asking…";
  try {
    const response = await fetch(form.action, { method: "POST", body: new URLSearchParams(new FormData(form)) });
    const pane = form.closest("#preview-pane");
    if (!pane) {
      location.assign(response.url);
      return;
    }
    const message = new URL(response.url).searchParams.get("aimsg") || `Failed (HTTP ${response.status}).`;
    const fresh = await fetch(`/preview?h=${encodeURIComponent(form.elements.h.value)}`);
    pane.innerHTML = await fresh.text();
    const flash = document.createElement("div");
    flash.className = "flash";
    flash.textContent = message;
    pane.prepend(flash);
  } catch {
    note.textContent = "The request failed.";
    button.disabled = false;
  }
});
