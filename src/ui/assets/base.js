function uiIcon(name) {
  return document.getElementById('ui-icon-' + name).content.firstElementChild.cloneNode(true);
}
function decorateIcons(root = document) {
  root.querySelectorAll('[data-icon]:not([data-icon-ready])').forEach(node => {
  node.prepend(uiIcon(node.dataset.icon));
  node.classList.add('button-content');
  node.dataset.iconReady = 'true';
  });
}
