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
