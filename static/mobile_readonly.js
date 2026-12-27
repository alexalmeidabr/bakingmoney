/* Loaded only by the optional HTTPS reader, before the dashboard. The server
   allowlist is the security boundary; these controls explain that boundary. */
(() => {
  'use strict';
  window.BakingMoneyMobileReadOnly = true;
  const nativeFetch = window.fetch.bind(window);
  window.fetch = async (input, init = {}) => {
    const response = await nativeFetch(input, init);
    if (response.status === 401) window.location.replace('/mobile/login');
    return response;
  };
  const mutation = /^(add\b|save\b|delete\b|remove\b|edit\b|re-?run\b|update\b|import\b|restore\b|execute\b|sync\b|discover\b|abandon\b|create\b|confirm\b|reset\b|analyse\b|analyze\b|build\b|refresh.*(?:prices|broker)|check pending replacement)/i;
  const blockedIds = new Set([
    'refresh-btn', 'ib-discover-refresh-btn', 'analysis-add-btn', 'analysis-symbol-input',
    'analysis-new-price-input', 'analysis-import-btn', 'analysis-refresh-prices-btn',
    'analysis-update-momentum-btn', 'analysis-rerun-selected-btn', 'analysis-check-events-btn',
    'analysis-detail-action-tab', 'analysis-add-external-scenario-btn', 'analysis-select-all',
  ]);
  function apply(root) {
    for (const node of root.querySelectorAll('button, input, [data-view]')) {
      const forbiddenView = node.matches('.menu-item') && !['analysis', 'positions', 'news-monitor'].includes(node.dataset.view);
      if (forbiddenView || blockedIds.has(node.id) ||
          (node.tagName === 'BUTTON' && mutation.test(node.textContent.trim())) ||
          node.matches('input[type="number"], input[type="file"], .analysis-row-select')) {
        node.hidden = true;
        node.disabled = true;
        node.dataset.mobileBlocked = 'true';
      }
    }
  }
  document.addEventListener('DOMContentLoaded', () => {
    const banner = document.createElement('div');
    banner.className = 'mobile-access-banner';
    const label = document.createElement('span');
    label.textContent = 'Read-only mobile access · Portfolio uses saved desktop data';
    const logout = document.createElement('button');
    logout.textContent = 'Sign out';
    logout.type = 'button';
    logout.addEventListener('click', async () => {
      const response = await nativeFetch('/mobile/logout', {method: 'POST'});
      if (response.ok || response.status === 401) window.location.replace('/mobile/login');
    });
    banner.append(label, logout);
    document.body.prepend(banner);
    apply(document);
    new MutationObserver(records => {
      for (const record of records) for (const node of record.addedNodes) {
        if (node.nodeType === 1) apply(node.parentElement || document);
      }
    }).observe(document.body, {childList: true, subtree: true});
    document.addEventListener('click', event => {
      if (event.target.closest('[data-mobile-blocked]')) {
        event.preventDefault(); event.stopImmediatePropagation();
      }
    }, true);
  });
})();
