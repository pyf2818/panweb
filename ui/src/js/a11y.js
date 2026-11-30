let activeLayer = null;
let layerReturnFocus = null;
const layerInertState = new WeakMap();
const LAYER_FOCUSABLE = [
  'a[href]:not([tabindex="-1"])', 'button:not([disabled]):not([tabindex="-1"])',
  'input:not([disabled]):not([tabindex="-1"])',
  'select:not([disabled]):not([tabindex="-1"])',
  'textarea:not([disabled]):not([tabindex="-1"])',
  '[tabindex]:not([tabindex="-1"])'
].join(",");

function layerVisible(el) {
  return !!(el && !el.hidden && el.getClientRects().length
    && getComputedStyle(el).visibility !== "hidden");
}

function focusLayerFirst(layer, selector) {
  const wanted = selector && layer.querySelector(selector);
  const first = layerVisible(wanted) ? wanted : Array.from(layer.querySelectorAll(LAYER_FOCUSABLE))
    .find(layerVisible);
  if (first) first.focus({preventScroll: true});
}

function openLayer(id, selector, returnFocus) {
  const layer = document.getElementById(id);
  if (!layer) return;
  const previousLayer = activeLayer;
  const focusSource = returnFocus || document.activeElement;
  if (previousLayer && previousLayer !== layer) closeTopLayer(false);
  layer.classList.add("show");
  layer.setAttribute("role", "dialog");
  layer.setAttribute("aria-modal", "true");
  const title = layer.querySelector(".modal-title, .app-name, .brand-name, .viz-head b");
  if (title) {
    if (!title.id) title.id = id + "-title";
    layer.setAttribute("aria-labelledby", title.id);
  }
  activeLayer = layer;
  layerReturnFocus = previousLayer && previousLayer.contains(focusSource)
    ? document.getElementById("assets-toggle") || document.body
    : focusSource;
  layerInertState.set(layer, new Map());
  Array.from(document.body.children).forEach(el => {
    if (el === layer || el.id === "sr-live" || el.classList.contains("drawer-backdrop")) return;
    layerInertState.get(layer).set(el, el.inert);
    el.inert = true;
  });
  setTimeout(() => {
    if (activeLayer === layer) focusLayerFirst(layer, selector);
  }, 0);
}

function closeLayer(id, restoreFocus = true) {
  const layer = document.getElementById(id);
  if (!layer) return;
  layer.classList.remove("show");
  if (id === "asset-rail") document.body.classList.remove("rail-open");
  if (id === "viz-rail") document.body.classList.remove("viz-open");
  layer.querySelectorAll('[role="combobox"][aria-expanded]').forEach(input => {
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  });
  const savedState = layerInertState.get(layer);
  if (savedState) {
    savedState.forEach((wasInert, el) => { el.inert = wasInert; });
    layerInertState.delete(layer);
  }
  if (activeLayer !== layer) return;
  activeLayer = null;
  if (restoreFocus && layerReturnFocus && layerReturnFocus.isConnected)
    layerReturnFocus.focus({preventScroll: true});
  layerReturnFocus = null;
}

function closeTopLayer(restoreFocus = true) {
  if (activeLayer) closeLayer(activeLayer.id, restoreFocus);
}

function trapLayerFocus(e) {
  if (!activeLayer) return;
  if (e.key === "Escape") {
    e.preventDefault();
    e.stopPropagation();
    closeTopLayer();
    return;
  }
  if (e.key !== "Tab") return;
  const items = Array.from(activeLayer.querySelectorAll(LAYER_FOCUSABLE)).filter(layerVisible);
  if (!items.length) { e.preventDefault(); return; }
  const first = items[0], last = items[items.length - 1];
  if (e.shiftKey && (document.activeElement === first || !activeLayer.contains(document.activeElement))) {
    e.preventDefault();
    last.focus();
  } else if (!e.shiftKey && document.activeElement === last) {
    e.preventDefault();
    first.focus();
  }
}

document.addEventListener("keydown", trapLayerFocus, true);
