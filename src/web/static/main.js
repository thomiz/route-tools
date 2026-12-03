(function () {
  "use strict";

  var TOAST_MS = 6000;
  var DAY_COUNT = 7;

  function rideInputs() {
    return Array.prototype.slice.call(
      document.querySelectorAll('input[name="ride"][form="wheel-form"]'));
  }

  function formatKm(km) {
    return km.toLocaleString("en-GB", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  }

  function updateRides() {
    var inputs = rideInputs();
    if (!inputs.length) return;
    var chosen = inputs.filter(function (input) { return input.checked; });
    var km = chosen.reduce(function (sum, input) {
      var row = input.closest(".li");
      return sum + parseFloat((row && row.dataset.km) || "0");
    }, 0);
    var count = document.querySelector("[data-ride-count]");
    if (count) {
      count.textContent = chosen.length + " of " + inputs.length + " chosen · " +
        formatKm(km) + " km";
    }
    var label = document.querySelector("[data-make-label]");
    if (label) {
      label.textContent = "Make wheel from " + chosen.length +
        (chosen.length === 1 ? " ride" : " rides");
    }
    var colours = {};
    var next = 0;
    inputs.forEach(function (input) {
      var row = input.closest(".li");
      if (!row) return;
      var swatch = row.querySelector(".sw");
      if (!swatch) return;
      if (!input.checked) {
        delete swatch.dataset.day;
        return;
      }
      var day = row.dataset.date || "";
      if (!(day in colours)) {
        colours[day] = String(next % DAY_COUNT + 1);
        next += 1;
      }
      swatch.dataset.day = colours[day];
    });
  }

  function updateScale(input) {
    var field = input.closest(".field");
    var out = field && field.querySelector("[data-scale-value]");
    if (out) out.textContent = input.value + " %";
  }

  function bindScale(root) {
    (root || document).querySelectorAll('input[name="map_scale"]').forEach(function (input) {
      if (input.dataset.scaleBound) return;
      input.dataset.scaleBound = "1";
      input.addEventListener("input", function () { updateScale(input); });
      updateScale(input);
    });
  }

  function startToast(toast) {
    if (toast.dataset.timerStarted) return;
    toast.dataset.timerStarted = "1";
    var left = TOAST_MS;
    var since = Date.now();
    var timer = null;
    function remove() { toast.remove(); }
    function run() { since = Date.now(); timer = setTimeout(remove, left); }
    function pause() {
      if (timer === null) return;
      clearTimeout(timer);
      timer = null;
      left -= Date.now() - since;
    }
    function resume() { if (timer === null) run(); }
    run();
    toast.addEventListener("mouseenter", pause);
    toast.addEventListener("mouseleave", resume);
    toast.addEventListener("focusin", pause);
    toast.addEventListener("focusout", resume);
  }

  function bindToasts(root) {
    root = root || document;
    if (root.matches && root.matches(".toast")) startToast(root);
    root.querySelectorAll(".toast").forEach(startToast);
  }

  function bind(root) {
    bindScale(root);
    bindToasts(root);
    updateRides();
  }

  document.addEventListener("change", function (event) {
    if (event.target.matches('input[name="ride"]')) updateRides();
  });

  document.addEventListener("click", function (event) {
    var choose = event.target.closest("[data-choose]");
    if (choose) {
      var value = choose.dataset.choose === "all";
      rideInputs().forEach(function (input) { if (!input.disabled) input.checked = value; });
      updateRides();
      return;
    }
    var button = event.target.closest("[data-remove]");
    if (!button) return;
    var target = button.closest(button.dataset.remove);
    if (target) target.remove();
  });

  function onReady() { bind(document); }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", onReady);
  } else {
    onReady();
  }
  document.addEventListener("htmx:load", function (event) { bind(event.target); });
})();
