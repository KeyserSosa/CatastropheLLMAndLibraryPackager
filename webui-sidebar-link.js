/* LocalLLM: adds an "Offline Library" item to the Open WebUI sidebar, linking to kiwix-serve. */
(function () {
  if (window.__offlineLibraryLink) return;
  window.__offlineLibraryLink = true;
  var MARK = 'offline-library-link';
  var URL = /* library origin */ null || location.protocol + '//' + location.hostname + ':8090/';
  var ICON = '<svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" class="size-3.75" style="width:15px;height:15px">' +
    '<path d="M12 6.5C10 5 7 4.5 4 5v13c3-.5 6 0 8 1.5 2-1.5 5-2 8-1.5V5c-3-.5-6 0-8 1.5Z"/><path d="M12 6.5v13"/></svg>';

  function wrapperOf(a) {
    // climb past single-child wrappers so the clone keeps the same spacing as the other items
    var el = a;
    while (el.parentElement && el.parentElement.children.length === 1 && el.parentElement.id !== 'sidebar') el = el.parentElement;
    return el;
  }

  function addAfter(a) {
    var w = wrapperOf(a);
    if (w.nextElementSibling && w.nextElementSibling.classList.contains(MARK)) return;
    var clone = w.cloneNode(true);
    clone.classList.add(MARK);
    var link = clone.tagName === 'A' ? clone : clone.querySelector('a');
    if (!link) return;
    link.removeAttribute('id');
    link.removeAttribute('draggable');
    link.setAttribute('href', URL);
    link.setAttribute('target', '_blank');
    link.setAttribute('rel', 'noopener');
    link.setAttribute('aria-label', 'Offline Library');
    link.setAttribute('title', 'Offline Library (Wikipedia, Stack Overflow, DevDocs…)');
    link.classList.remove('bg-base-100', 'dark:bg-base-900', 'bg-gray-100', 'dark:bg-gray-900'); // don't look "selected"
    var svg = clone.querySelector('svg');
    if (svg) svg.outerHTML = ICON;
    var walker = document.createTreeWalker(clone, NodeFilter.SHOW_TEXT);
    var n;
    while ((n = walker.nextNode())) if (n.nodeValue.trim() === 'Workspace') n.nodeValue = n.nodeValue.replace('Workspace', 'Offline Library');
    w.parentNode.insertBefore(clone, w.nextSibling);
  }

  function scan() {
    var root = document.getElementById('sidebar') || document;
    root.querySelectorAll('a[href="/workspace"]').forEach(function (a) {
      if (!a.closest('.' + MARK)) addAfter(a);
    });
  }

  var queued = false;
  new MutationObserver(function () {
    if (queued) return;
    queued = true;
    requestAnimationFrame(function () { queued = false; scan(); });
  }).observe(document.documentElement, { childList: true, subtree: true });
  document.addEventListener('DOMContentLoaded', scan);
  scan();
})();
