/* Enterprise RAG landing page: progressive enhancement only. Everything works without JS. */
(() => {
  "use strict";

  const root = document.documentElement;
  root.classList.remove("no-js");

  // Sticky nav state
  const nav = document.querySelector("[data-nav]");
  if (nav) {
    const onScroll = () => nav.classList.toggle("is-scrolled", window.scrollY > 8);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
  }

  // Mobile menu
  const toggle = document.querySelector("[data-nav-toggle]");
  const menu = document.getElementById("primary-nav");
  if (toggle && menu) {
    const label = toggle.querySelector(".sr-only");
    const setOpen = (open) => {
      menu.classList.toggle("is-open", open);
      toggle.setAttribute("aria-expanded", String(open));
      if (label) label.textContent = open ? "Close menu" : "Open menu";
    };
    toggle.addEventListener("click", () => {
      const open = toggle.getAttribute("aria-expanded") !== "true";
      setOpen(open);
      // The links come before the toggle in the DOM, so move focus into the menu for keyboard users.
      if (open) menu.querySelector("a")?.focus();
    });
    menu.addEventListener("click", (event) => {
      if (event.target.closest("a")) setOpen(false);
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && menu.classList.contains("is-open")) {
        setOpen(false);
        toggle.focus();
      }
    });
    window.matchMedia("(max-width: 860px)").addEventListener("change", (mq) => {
      if (!mq.matches) setOpen(false); // same breakpoint as the CSS
    });
  }

  // Embedded aws assistant
  document.querySelectorAll("[data-assistant-frame]").forEach((frame) => {
    const preview = frame.closest(".assistant-preview");
    if (!preview) return;
    try {
      const app = new URL(frame.src, window.location.href);
      if (app.origin === window.location.origin) preview.classList.add("is-unconfigured");
    } catch {
      preview.classList.add("is-unconfigured");
    }
  });

  // Knowledge workspace tabs
  const workspace = document.querySelector(".assistant-preview");
  if (workspace) {
    const tabs = Array.from(workspace.querySelectorAll("[data-assistant-tab]"));
    const panels = Array.from(workspace.querySelectorAll("[data-assistant-panel]"));
    const selectTab = (tab, focus = false) => {
      const name = tab.dataset.assistantTab;
      tabs.forEach((item) => {
        const active = item === tab;
        item.setAttribute("aria-selected", String(active));
        item.tabIndex = active ? 0 : -1;
      });
      panels.forEach((panel) => {
        panel.hidden = panel.dataset.assistantPanel !== name;
      });
      if (focus) tab.focus();
    };
    tabs.forEach((tab, index) => {
      tab.addEventListener("click", () => selectTab(tab));
      tab.addEventListener("keydown", (event) => {
        const keys = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };
        let next = null;
        if (event.key in keys) next = tabs[(index + keys[event.key] + tabs.length) % tabs.length];
        else if (event.key === "Home") next = tabs[0];
        else if (event.key === "End") next = tabs[tabs.length - 1];
        if (next) {
          event.preventDefault();
          selectTab(next, true);
        }
      });
    });
    workspace.querySelector("[data-open-chat]")?.addEventListener("click", () => {
      selectTab(tabs.find((tab) => tab.dataset.assistantTab === "chat") || tabs[0]);
    });
  }

  // Reveal on scroll
  const revealables = document.querySelectorAll(".reveal");
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (reduceMotion || !("IntersectionObserver" in window)) {
    revealables.forEach((el) => el.classList.add("is-visible"));
  } else {
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add("is-visible");
            observer.unobserve(entry.target);
          }
        });
      },
      { rootMargin: "0px 0px -8% 0px", threshold: 0.08 }
    );
    revealables.forEach((el) => observer.observe(el));
  }

  // Role demo (tabs)
  const demo = document.querySelector("[data-demo]");
  if (demo) {
    const CLEARANCE = { guest: 0, employee: 1, manager: 2, hr: 3 };
    const DENIED = "I couldn’t find anything about that in the documents you can access.";
    const GRANTED = "Alex Chen’s current salary is $115,000 [1].";
    const tabs = Array.from(demo.querySelectorAll('[role="tab"]'));
    const panel = demo.querySelector('[role="tabpanel"]');
    const answer = demo.querySelector("[data-demo-answer]");
    const folders = demo.querySelectorAll(".folders li");

    const render = (text) => {
      // Build the answer with a styled citation chip, without innerHTML.
      answer.textContent = "";
      const parts = text.split(/(\[\d+\])/);
      parts.forEach((part) => {
        if (/^\[\d+\]$/.test(part)) {
          const chip = document.createElement("span");
          chip.className = "cite";
          chip.textContent = part;
          answer.append(chip);
        } else if (part) {
          answer.append(document.createTextNode(part));
        }
      });
    };

    const select = (tab, focus = false) => {
      const role = tab.dataset.role;
      const level = CLEARANCE[role] ?? 0;
      tabs.forEach((t) => {
        const active = t === tab;
        t.setAttribute("aria-selected", String(active));
        t.tabIndex = active ? 0 : -1;
      });
      panel.setAttribute("aria-labelledby", tab.id);
      folders.forEach((li) => li.classList.toggle("is-locked", Number(li.dataset.level) > level));
      const granted = level >= 3;
      render(granted ? GRANTED : DENIED);
      answer.classList.toggle("is-granted", granted);
      if (focus) tab.focus();
    };

    tabs.forEach((tab, index) => {
      tab.addEventListener("click", () => select(tab));
      tab.addEventListener("keydown", (event) => {
        const keys = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };
        let next = null;
        if (event.key in keys) next = tabs[(index + keys[event.key] + tabs.length) % tabs.length];
        else if (event.key === "Home") next = tabs[0];
        else if (event.key === "End") next = tabs[tabs.length - 1];
        if (next) {
          event.preventDefault();
          select(next, true);
        }
      });
    });

    select(tabs.find((t) => t.getAttribute("aria-selected") === "true") || tabs[0]);
  }

  // Copy button
  document.querySelectorAll("[data-copy]").forEach((button) => {
    const target = document.querySelector(button.dataset.copy);
    if (!target) return;
    const original = button.textContent;
    button.addEventListener("click", async () => {
      const text = target.innerText.trim();
      let ok = false;
      try {
        await navigator.clipboard.writeText(text);
        ok = true;
      } catch {
        const range = document.createRange();
        range.selectNodeContents(target);
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        ok = Boolean(document.execCommand && document.execCommand("copy"));
        if (ok) selection.removeAllRanges(); // otherwise leave it selected for Ctrl+C
      }
      button.textContent = ok ? "Copied" : "Press Ctrl+C";
      button.classList.toggle("is-done", ok);
      window.setTimeout(() => {
        button.textContent = original;
        button.classList.remove("is-done");
      }, 1800);
    });
  });

  // Footer year
  document.querySelectorAll("[data-year]").forEach((el) => {
    el.textContent = String(new Date().getFullYear());
  });
})();
