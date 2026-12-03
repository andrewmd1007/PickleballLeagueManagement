for (const form of document.querySelectorAll("[data-score-form]")) {
  const output = form.querySelector("[data-score-preview]");
  const target = Number(form.dataset.target);
  const margin = Number(form.dataset.margin);
  const cap = Number(form.dataset.cap) || Infinity;
  const needed = Math.floor(Number(form.dataset.series) / 2) + 1;

  const update = () => {
    const wins = [0, 0];
    const kind = form.querySelector("[name=kind]")?.value ?? "scored";
    const override = form.querySelector("[name=override]")?.checked ?? false;
    output.textContent = "";
    if (kind !== "scored") return;

    for (const game of form.querySelectorAll("[data-score-game]")) {
      const [one, two] = [...game.querySelectorAll("[data-score-input]")].map(input => input.valueAsNumber);
      if (!Number.isFinite(one) || !Number.isFinite(two)) return;
      const winner = Math.max(one, two);
      const loser = Math.min(one, two);
      if (one === two || (!override && winner !== Math.min(cap, Math.max(target, loser + margin)))) {
        output.textContent = "Check the game ending score.";
        return;
      }
      wins[one > two ? 0 : 1] += 1;
      if (wins.includes(needed)) {
        output.textContent = "Winner preview: Side " + (wins.indexOf(needed) + 1);
        return;
      }
    }
  };

  form.addEventListener("input", update);
  update();
}


for (const form of document.querySelectorAll("[data-score-form]")) {
  const status = form.querySelector("[data-score-connection]");
  const fields = Array.from(form.querySelectorAll("[data-score-input]"));
  const prefix = `score-draft:${form.dataset.actor}:${location.pathname}:`;
  const key = prefix + form.elements.match_revision.value + ":" + form.elements.expected.value;

  function updateConnection() {
    status.hidden = navigator.onLine;
  }

  window.addEventListener("online", updateConnection);
  window.addEventListener("offline", updateConnection);
  updateConnection();

  try {
    const obsolete = Object.keys(sessionStorage).filter(old => old.startsWith(prefix) && !old.startsWith(key + ":"));
    obsolete.forEach(old => sessionStorage.removeItem(old));

    for (const input of fields) {
      const value = sessionStorage.getItem(key + ":" + input.name);
      if (value !== null && /^\d{0,5}$/.test(value)) {
        input.value = value;
        input.dispatchEvent(new Event("input", { bubbles: true }));
      }
    }
    form.addEventListener("input", event => {
      const input = event.target;
      if (fields.includes(input)) {
        try {
          sessionStorage.setItem(key + ":" + input.name, input.value);
        } catch (error) {
          if (!(error instanceof DOMException)) throw error;
        }
      }
    });
  } catch (error) {
    if (!(error instanceof DOMException)) throw error;
  }

  form.addEventListener("submit", event => {
    if (!navigator.onLine) {
      event.preventDefault();
      status.hidden = false;
    }
  });
}
