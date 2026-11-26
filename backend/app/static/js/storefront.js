(() => {
  const dismissButton = document.querySelector("[data-dismiss-announcement]");
  const announcement = document.getElementById("announcement");
  dismissButton?.addEventListener("click", () => announcement?.remove());

  const panel = document.getElementById("category-panel");
  const scrim = document.getElementById("category-scrim");
  const triggers = [...document.querySelectorAll("[data-category-open]")];
  const closeButtons = [...document.querySelectorAll("[data-category-close]")];
  if (!panel || !scrim || !triggers.length) return;

  let returnFocus = null;
  const setExpanded = (expanded) => triggers.forEach((trigger) => trigger.setAttribute("aria-expanded", String(expanded)));
  const openPanel = (trigger) => {
    if (!panel.hidden) return closePanel();
    returnFocus = trigger;
    panel.hidden = false;
    scrim.hidden = false;
    document.body.classList.add("menu-open");
    setExpanded(true);
    requestAnimationFrame(() => panel.querySelector("a, button")?.focus());
  };
  const closePanel = () => {
    if (panel.hidden) return;
    panel.hidden = true;
    scrim.hidden = true;
    document.body.classList.remove("menu-open");
    setExpanded(false);
    returnFocus?.focus();
  };

  triggers.forEach((trigger) => trigger.addEventListener("click", () => openPanel(trigger)));
  closeButtons.forEach((button) => button.addEventListener("click", closePanel));
  panel.addEventListener("click", (event) => {
    if (event.target.closest("a")) closePanel();
  });
  document.addEventListener("keydown", (event) => {
    if (panel.hidden) return;
    if (event.key === "Escape") {
      event.preventDefault();
      closePanel();
      return;
    }
    if (event.key !== "Tab") return;
    const focusable = [...panel.querySelectorAll('a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])')];
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  });
})();
