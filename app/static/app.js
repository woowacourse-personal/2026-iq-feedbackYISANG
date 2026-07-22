// 네트워크 CDN 없이도 폼 이중 제출을 막는 최소 progressive enhancement.
document.addEventListener("submit", (event) => {
  const form = event.target;
  if (!(form instanceof HTMLFormElement)) return;

  window.setTimeout(() => {
    form.querySelectorAll("button[type='submit'], input[type='submit']")
      .forEach((button) => {
        button.disabled = true;
        button.setAttribute("aria-busy", "true");
      });
  }, 0);
});

// HTMX로 필터가 바뀔 때 갱신 범위와 결과를 보조기기에도 전달한다.
document.addEventListener("htmx:beforeRequest", (event) => {
  if (!event.target.closest?.("#board")) return;
  document.getElementById("board")?.setAttribute("aria-busy", "true");
});

document.addEventListener("htmx:afterSettle", (event) => {
  if (event.detail?.target?.id !== "board") return;
  const board = document.getElementById("board");
  board?.removeAttribute("aria-busy");
  board?.focus({ preventScroll: true });
  initializeRevealMotion(board);

  board?.classList.remove("board-enter");
  window.requestAnimationFrame(() => board?.classList.add("board-enter"));
});

["htmx:responseError", "htmx:sendError", "htmx:timeout"].forEach((eventName) => {
  document.addEventListener(eventName, () => {
    document.getElementById("board")?.removeAttribute("aria-busy");
  });
});

// 계정 메뉴는 기본 details 동작을 유지하면서 바깥 클릭과 Esc도 지원한다.
document.addEventListener("click", (event) => {
  const menu = document.querySelector(".account-menu[open]");
  if (menu && !menu.contains(event.target)) {
    menu.removeAttribute("open");
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;

  const menu = document.querySelector(".account-menu[open]");
  if (!menu) return;

  menu.removeAttribute("open");
  menu.querySelector("summary")?.focus();
});

// 화면에 들어온 핵심 구간만 한 번 드러내고, HTMX로 바뀐 목록에도 다시 적용한다.
const revealSelector = [
  ".hero-copy",
  ".vibe-loop",
  ".board-head",
  ".board-controls",
  "#board > .cards",
  "#board > .empty",
  ".page-heading",
  ".mission-source",
  ".profile-card",
  ".form-layout",
  ".result-grid",
  ".response-list",
  ".reputation-card",
  ".dashboard-section",
  ".error-page",
].join(",");

const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
const revealObserver = !reduceMotion.matches && "IntersectionObserver" in window
  ? new IntersectionObserver((entries, observer) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        entry.target.classList.add("is-visible");
        observer.unobserve(entry.target);
      });
    }, { threshold: 0.08, rootMargin: "0px 0px -6%" })
  : null;

function initializeRevealMotion(root = document) {
  if (!revealObserver) return;

  document.documentElement.classList.add("motion-ready");
  const targets = [
    ...(root.matches?.(revealSelector) ? [root] : []),
    ...(root.querySelectorAll?.(revealSelector) ?? []),
  ];
  targets.forEach((target, index) => {
    if (target.dataset.revealBound === "true") return;
    target.dataset.revealBound = "true";
    target.classList.add("reveal-item");
    target.style.setProperty("--reveal-delay", `${Math.min(index % 5, 4) * 55}ms`);
    revealObserver.observe(target);
  });
}

initializeRevealMotion();
document.addEventListener("htmx:load", (event) => {
  initializeRevealMotion(event.detail?.elt ?? document);
  synchronizeHeader();
});

// 스크롤이 시작되면 헤더의 높이와 그림자만 살짝 바꿔 현재 위치감을 준다.
let scrollFrame = 0;

function synchronizeHeader() {
  document.querySelector(".site-header")
    ?.classList.toggle("is-scrolled", window.scrollY > 12);
  scrollFrame = 0;
}

synchronizeHeader();
window.addEventListener("scroll", () => {
  if (scrollFrame) return;
  scrollFrame = window.requestAnimationFrame(synchronizeHeader);
}, { passive: true });
