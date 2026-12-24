// Reusable bottom-sheet toggle (mobile panel) + PWA install prompt.
window.toggleBottomSheet = function (id, force) {
  const el = document.getElementById(id);
  if (!el) return;
  el.classList.toggle("open", force);
};
let _deferredInstall = null;
window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault();
  _deferredInstall = e;
  document.querySelector("#installBtn").hidden = false;
});
document.querySelector("#installBtn").addEventListener("click", () => {
  if (window.matchMedia("(max-width: 480px)").matches) {
    window.toggleBottomSheet("installSheet", true);
  } else {
    document.querySelector("#installSheetInstall").click();
  }
});
document.querySelector("#installSheetClose").addEventListener("click", () => {
  window.toggleBottomSheet("installSheet", false);
});
document.querySelector("#installSheetInstall").addEventListener("click", async () => {
  window.toggleBottomSheet("installSheet", false);
  if (!_deferredInstall) return;
  _deferredInstall.prompt();
  await _deferredInstall.userChoice;
  _deferredInstall = null;
  document.querySelector("#installBtn").hidden = true;
});
