(() => {
  const EMO = ["🔥", "❤️", "😂", "🚀", "👍", "✨", "🎉", "🤔", "💯", "👀", "😍", "🙌", "⚡", "🫶", "🫡", "🥳"];

  function initHero(scope) {
    scope.querySelectorAll("[data-wxs-hero]").forEach((root) => {
      if (root.dataset.bound) return;
      root.dataset.bound = "1";
      const h = root.querySelector(".u216-h");
      if (h && !h.textContent.trim()) h.textContent = "VOID-GPT Studio";
      root.querySelector(".u216-re")?.addEventListener("click", () => {
        root.style.transform = "scale(0.98)";
        setTimeout(() => { root.style.transform = ""; }, 180);
      });
    });
  }

  function initEmote(scope) {
    scope.querySelectorAll("[data-wxs-emote]").forEach((box) => {
      if (box.dataset.bound) return;
      box.dataset.bound = "1";
      const btn = box.querySelector(".wxs-emote-btn");
      const pk = box.querySelector(".u477-pk");
      const g = box.querySelector(".u477-g");
      const rx = box.querySelector(".u477-rx");
      const counts = new Map();

      btn?.addEventListener("click", (e) => {
        e.stopPropagation();
        if (pk) pk.hidden = !pk.hidden;
      });

      if (g && !g.childElementCount) {
        EMO.forEach((emoji) => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "u477-e";
          b.textContent = emoji;
          b.addEventListener("click", () => {
            const next = (counts.get(emoji) || 0) + 1;
            counts.set(emoji, next);
            let li = rx?.querySelector(`[data-e="${emoji}"]`);
            if (!li && rx) {
              li = document.createElement("li");
              li.dataset.e = emoji;
              rx.appendChild(li);
            }
            if (li) li.textContent = `${emoji} ${next}`;
            if (pk) pk.hidden = true;
          });
          g.appendChild(b);
        });
      }

      document.addEventListener("click", (e) => {
        if (pk && !pk.hidden && !box.contains(e.target)) pk.hidden = true;
      });
    });
  }

  function initAvatar(scope) {
    scope.querySelectorAll("[data-wxs-avatar]").forEach((root) => {
      if (root.dataset.bound) return;
      root.dataset.bound = "1";
      const av = root.querySelector(".u408-av");
      const close = () => {
        root.classList.remove("is-open");
        av?.setAttribute("aria-expanded", "false");
      };
      av?.addEventListener("click", (e) => {
        e.stopPropagation();
        const open = root.classList.toggle("is-open");
        av.setAttribute("aria-expanded", String(open));
      });
      root.querySelectorAll(".u408-it").forEach((it) => {
        it.addEventListener("click", () => {
          window.dispatchEvent(new CustomEvent("wxs:account-action", { detail: { action: it.dataset.action } }));
          close();
        });
      });
      document.addEventListener("click", (e) => {
        if (!root.contains(e.target)) close();
      });
    });
  }

  function initAuth(scope) {
    scope.querySelectorAll("[data-wxs-auth]").forEach((shell) => {
      if (shell.dataset.bound) return;
      shell.dataset.bound = "1";
      const inp = shell.querySelector(".u404-in");
      const go = shell.querySelector(".u404-go");
      let mode = "login";
      shell.querySelectorAll(".wxs-auth-tab").forEach((t) => {
        t.addEventListener("click", () => { mode = t.dataset.mode || "login"; });
      });
      inp?.addEventListener("input", () => {
        go?.classList.toggle("is-awake", (inp.value || "").length >= 4);
      });
      go?.addEventListener("click", () => {
        window.dispatchEvent(new CustomEvent("wxs:auth-submit", {
          detail: {
            mode,
            email: shell.querySelector(".wxs-auth-email")?.value || "",
            password: inp?.value || ""
          }
        }));
      });
    });
  }

  function initToast(scope) {
    scope.querySelectorAll("[data-wxs-toast-stack]").forEach((root) => {
      if (root.dataset.bound) return;
      root.dataset.bound = "1";
      const rg = root.querySelector(".u435-rg");
      window.wxsToast = (msg, onUndo) => {
        if (!rg) return;
        const el = document.createElement("div");
        el.className = "u435-t";
        const span = document.createElement("span");
        span.textContent = msg;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "u435-un";
        btn.textContent = "Undo";
        btn.addEventListener("click", () => {
          onUndo?.();
          el.remove();
        });
        el.append(span, btn);
        rg.appendChild(el);
        setTimeout(() => el.remove(), 4500);
      };
    });
  }

  function initDelete(scope) {
    scope.querySelectorAll("[data-wxs-delete-modal]").forEach((backdrop) => {
      if (backdrop.dataset.bound) return;
      backdrop.dataset.bound = "1";
      let confirmFn = null;
      const close = () => { backdrop.hidden = true; };
      backdrop.querySelector(".u436-no")?.addEventListener("click", close);
      backdrop.querySelector(".u436-ok")?.addEventListener("click", async () => {
        await confirmFn?.();
        close();
      });
      window.wxsConfirmDelete = ({ title, desc, onConfirm }) => {
        const titleEl = backdrop.querySelector("[data-del-title]");
        const descEl = backdrop.querySelector("[data-del-desc]");
        if (titleEl) titleEl.textContent = title || "Delete?";
        if (descEl) descEl.textContent = desc || "Cannot be undone.";
        confirmFn = onConfirm;
        backdrop.hidden = false;
      };
    });
  }

  window.wxsInitUI = (scope = document) => {
    initHero(scope);
    initEmote(scope);
    initAvatar(scope);
    initAuth(scope);
    initToast(scope);
    initDelete(scope);
  };

  document.addEventListener("DOMContentLoaded", () => window.wxsInitUI());
})();