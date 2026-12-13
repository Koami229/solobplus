/* Intro SOLOB+ : une fois par session, sur la page qui contient #intro. */
(function () {
  var intro = document.getElementById("intro");
  if (!intro || typeof logoFull !== "function") return;
  var qs = new URLSearchParams(location.search);
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var seen = false;
  try { seen = sessionStorage.getItem("solobIntroSeen") === "1"; } catch (e) {}
  var mode = qs.get("intro");
  if (qs.has("nointro") || (seen && mode !== "1" && mode !== "hold")) {
    intro.hidden = true;
    return;
  }
  var timer = null;
  function endIntro() {
    clearTimeout(timer);
    document.documentElement.classList.remove("intro-lock");
    var root = document.getElementById("contenu");
    if (root) root.classList.add("enter");
    intro.classList.add("out");
    setTimeout(function () {
      intro.hidden = true;
      intro.innerHTML = "";
      if (root) root.classList.remove("enter");
    }, 700);
    try { sessionStorage.setItem("solobIntroSeen", "1"); } catch (e) {}
  }
  document.documentElement.classList.add("intro-lock");
  intro.className = "";
  intro.hidden = false;
  intro.innerHTML = '<div class="halo"></div>' + logoFull({ variant: "dark", cls: "anim" }) + '<button class="skip" type="button">Passer</button>';
  var skip = intro.querySelector(".skip");
  if (skip) skip.addEventListener("click", endIntro);
  if (mode !== "hold") timer = setTimeout(endIntro, reduce ? 1400 : 3250);
})();
