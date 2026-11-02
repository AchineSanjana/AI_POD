/* Small, local SVG icon system; no icon fonts or network dependencies. */
(() => {
  const paths = {
    overview: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
    setup: 'M12 3v4 M12 17v4 M3 12h4 M17 12h4 M6 6l3 3 M15 15l3 3 M6 18l3-3 M15 9l3-3',
    integration: 'M8 6l-6 6 6 6 M16 6l6 6-6 6 M14 3l-4 18',
    businesses: 'M3 21V7h7v14 M10 21V3h11v18 M6 10v1 M6 15v1 M14 7h3 M14 12h3 M14 17h3',
    usage: 'M4 3v18h17 M9 16v-4 M14 16V8 M19 16V5',
    settings: 'M4 7h16 M4 17h16 M8 4v6 M16 14v6'
  };
  const icon = (path) => {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '1.6');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');
    const drawing = document.createElementNS(svg.namespaceURI, 'path');
    drawing.setAttribute('d', path);
    svg.append(drawing);
    return svg;
  };
  document.querySelectorAll('.nav-item').forEach((item) => {
    const span = item.querySelector('span');
    if (span && paths[item.dataset.view]) span.replaceWith(icon(paths[item.dataset.view]));
  });
  document.querySelectorAll('.brand-mark').forEach((mark) => mark.replaceChildren(icon('M4 17L12 3l8 14 M8 12h8 M4 21h16')));
})();
