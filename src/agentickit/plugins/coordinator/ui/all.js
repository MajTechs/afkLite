/* PC-wide coordinator (plugin): its PROJECTS page in the top nav of every page. */
(function () {
  const nav = document.querySelector('header.afkbar .afk-nav') || document.querySelector('.d1nav');
  if (nav && !nav.querySelector('a.np[href="/projects"]')) {
    nav.insertAdjacentHTML('beforeend', '<a class="np" href="/projects">PROJECTS</a>');
    if (window.AFKBAR) AFKBAR.fit();
  }
})();
