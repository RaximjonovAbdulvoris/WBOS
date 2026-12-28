"use strict";
const all = (s) => document.querySelectorAll(s);

function show(key) {
  const button = document.querySelector(`[data-photo="${key}"]`);
  const big = document.getElementById("big");
  if (!button || !big || button.getAttribute("aria-pressed") === "true") return;
  all("[data-photo]").forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
  big.href = button.dataset.src;
  big.firstElementChild.src = button.dataset.src;
  big.firstElementChild.alt = button.dataset.label;
  document.getElementById("big-name").textContent = button.dataset.label;
}

async function copy(text, button) {
  const old = button.textContent;
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = "Olindi";
  } catch {
    button.textContent = "Bo'lmadi";
  }
  setTimeout(() => { button.textContent = old; }, 1200);
}

all("[data-photo]").forEach((b) => b.addEventListener("click", () => show(b.dataset.photo)));
all("[data-source]").forEach((i) => i.addEventListener("focus", () => show(i.dataset.source)));
all("[data-copy]").forEach((b) => b.addEventListener("click", () => {
  if (b.textContent === "Nusxa") copy(document.getElementById(b.dataset.copy).value, b);
}));
document.getElementById("copy-all")?.addEventListener("click", (e) => {
  const lines = [...all("#card .field")].map((f) =>
    `${f.querySelector("label").textContent}: ${f.querySelector("input").value}`);
  if (e.target.textContent !== "Olindi") copy(lines.join("\n"), e.target);
});
document.querySelector(".chat")?.lastElementChild?.scrollIntoView({ block: "nearest" });
