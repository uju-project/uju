// Keeps the current page when the language is changed in the header.
// The English and Korean sites have the same pages under the same paths, so the link of each
// language becomes "that language's root + the path of this page below the current root".
(function () {
  function update() {
    var links = document.querySelectorAll(".md-select__link[hreflang]");
    var roots = {};
    links.forEach(function (link) {
      if (!link.dataset.root) {
        link.dataset.root = new URL(link.getAttribute("href"), location.href).pathname;
      }
      roots[link.getAttribute("hreflang")] = link.dataset.root;
    });
    var current = roots[document.documentElement.lang];
    if (!current || location.pathname.indexOf(current) !== 0) {
      return;
    }
    var page = location.pathname.slice(current.length);
    links.forEach(function (link) {
      link.setAttribute("href", link.dataset.root + page);
    });
  }
  if (window.document$) {
    window.document$.subscribe(update);
  } else {
    document.addEventListener("DOMContentLoaded", update);
  }
})();
