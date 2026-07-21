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
});

// 마이 메뉴는 기본 details 동작을 유지하면서 바깥 클릭과 Esc도 지원한다.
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
