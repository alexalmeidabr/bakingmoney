(function exposeNavigation(root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  root.BakingMoneyNavigation = api;
}(typeof globalThis !== 'undefined' ? globalThis : this, function navigationFactory() {
  'use strict';

  const MAIN_VIEWS = new Set([
    'analysis', 'positions', 'action-plan', 'action-plan-simulator',
    'earnings-review', 'alerts', 'prompt', 'configuration', 'backup', 'database-health',
    'paper-trading', 'news-monitor',
  ]);

  function normalizedSymbol(value) {
    const symbol = String(value || '').trim().toUpperCase();
    return symbol || null;
  }

  function normalizeScreen(value) {
    if (!value || typeof value !== 'object' || !MAIN_VIEWS.has(value.view)) return null;
    const screen = { view: value.view };
    if (value.view === 'action-plan-simulator' && value.simulationId != null) {
      const simulationId = String(value.simulationId).trim();
      if (!simulationId) return null;
      screen.simulationId = simulationId;
    }
    if (value.view === 'earnings-review' && value.tab != null) {
      if (!['calendar', 'workflow'].includes(value.tab)) return null;
      screen.tab = value.tab;
    }
    if (value.detail == null) return screen;
    const detail = value.detail;
    if (!detail || typeof detail !== 'object') return null;

    if (detail.kind === 'analysis') {
      if (!['analysis', 'positions', 'action-plan', 'action-plan-simulator', 'earnings-review'].includes(value.view)) return null;
      const symbol = normalizedSymbol(detail.symbol);
      if (!symbol) return null;
      screen.detail = { kind: 'analysis', symbol };
      if (detail.versionId != null && String(detail.versionId).trim()) screen.detail.versionId = String(detail.versionId);
      return screen;
    }
    if (detail.kind === 'action') {
      if (!['action-plan', 'action-plan-simulator'].includes(value.view)) return null;
      const symbol = normalizedSymbol(detail.symbol);
      if (!symbol) return null;
      screen.detail = { kind: 'action', symbol };
      return screen;
    }
    if (detail.kind === 'news-story') {
      const symbol = normalizedSymbol(detail.symbol);
      const storyId = typeof detail.storyId === 'string' ? detail.storyId.trim() : '';
      if (value.view !== 'news-monitor' || !symbol || !/^[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}$/.test(storyId)) return null;
      screen.detail = { kind: 'news-story', symbol, storyId };
      return screen;
    }
    if (detail.kind === 'alert') {
      if (value.view !== 'alerts' || detail.alertId == null || !String(detail.alertId).trim()) return null;
      screen.detail = { kind: 'alert', alertId: String(detail.alertId) };
      return screen;
    }
    if (detail.kind === 'earnings-symbol') {
      if (value.view !== 'earnings-review') return null;
      const symbol = normalizedSymbol(detail.symbol);
      if (!symbol) return null;
      screen.detail = { kind: 'earnings-symbol', symbol };
      return screen;
    }
    if (detail.kind === 'earnings-review') {
      const symbol = normalizedSymbol(detail.symbol);
      const reviewId = Number(detail.reviewId);
      if (value.view !== 'earnings-review' || !symbol || !Number.isFinite(reviewId)) return null;
      screen.detail = { kind: 'earnings-review', symbol, reviewId };
      return screen;
    }
    return null;
  }

  function screensEqual(left, right) {
    return JSON.stringify(left) === JSON.stringify(right);
  }

  function parseEntry(value) {
    if (!value || value.bakingMoneyNavigation !== 1 || !Number.isInteger(value.sequence) || value.sequence < 0) return null;
    const screen = normalizeScreen(value.screen);
    return screen ? { sequence: value.sequence, screen } : null;
  }

  function createController({ history, eventTarget, render, canLeave = () => true, fallbackScreen = { view: 'analysis' } }) {
    let activeScreen = null;
    let activeSequence = null;
    let pendingScreen = null;
    let navigationRevision = 0;
    let recoverySequence = null;
    let leaveDecision = null;

    const entry = (sequence, screen) => ({ bakingMoneyNavigation: 1, sequence, screen });

    async function allowed(target) {
      if (!leaveDecision || !screensEqual(leaveDecision.from, activeScreen)) {
        const from = activeScreen;
        const promise = Promise.resolve()
          .then(() => canLeave(from, target))
          .then((result) => result !== false, () => false);
        leaveDecision = { from, promise };
      }
      return leaveDecision.promise;
    }

    async function apply(target, sequence, revision) {
      if (revision !== navigationRevision) return null;
      pendingScreen = target;
      const rendered = await render(target);
      if (revision !== navigationRevision) return null;
      pendingScreen = null;
      if (rendered === false) {
        if (activeScreen) {
          pendingScreen = activeScreen;
          await render(activeScreen);
          if (revision === navigationRevision) pendingScreen = null;
        }
        return false;
      }
      activeScreen = target;
      activeSequence = sequence;
      leaveDecision = null;
      return true;
    }

    function compensateToActiveEntry() {
      if (recoverySequence != null || activeSequence == null) return;
      recoverySequence = activeSequence;
      pendingScreen = null;
      const browserEntry = parseEntry(history.state);
      if (!browserEntry) return;
      const correction = recoverySequence - browserEntry.sequence;
      if (correction) history.go(correction);
      else {
        recoverySequence = null;
        leaveDecision = null;
      }
    }

    async function onPopState(event) {
      const target = parseEntry(event.state);
      if (!target) return;
      const revision = ++navigationRevision;
      if (recoverySequence != null) {
        pendingScreen = null;
        if (target.sequence === recoverySequence) {
          recoverySequence = null;
          leaveDecision = null;
          return;
        }
        const browserEntry = parseEntry(history.state);
        if (browserEntry) {
          const correction = recoverySequence - browserEntry.sequence;
          if (correction) history.go(correction);
        }
        return;
      }
      if (target.sequence === activeSequence && screensEqual(target.screen, activeScreen) && !pendingScreen) return;
      if (!(await allowed(target.screen))) {
        compensateToActiveEntry();
        return;
      }
      if (revision !== navigationRevision) return;
      const applied = await apply(target.screen, target.sequence, revision);
      if (applied === false) compensateToActiveEntry();
    }

    eventTarget.addEventListener('popstate', onPopState);

    return {
      async initialize() {
        const restored = parseEntry(history.state);
        const revision = ++navigationRevision;
        if (restored) return apply(restored.screen, restored.sequence, revision);
        const initial = normalizeScreen(fallbackScreen) || { view: 'analysis' };
        if (!(await apply(initial, 0, revision))) return false;
        history.replaceState(entry(0, initial), '');
        return true;
      },

      async navigate(value) {
        const target = normalizeScreen(value);
        if (!target) return false;
        const revision = ++navigationRevision;
        const alreadyActive = screensEqual(target, activeScreen);
        if (alreadyActive && !pendingScreen) return true;
        if (!(await allowed(target))) {
          leaveDecision = null;
          return false;
        }
        if (revision !== navigationRevision) return false;
        const browserEntry = parseEntry(history.state);
        const nextSequence = alreadyActive
          ? activeSequence
          : (browserEntry?.sequence ?? activeSequence ?? -1) + 1;
        const applied = await apply(target, nextSequence, revision);
        if (applied !== true) return false;
        if (alreadyActive) return true;
        history.pushState(entry(nextSequence, target), '');
        return true;
      },

      synchronize(value) {
        const target = normalizeScreen(value);
        if (!target) return false;
        navigationRevision += 1;
        pendingScreen = null;
        recoverySequence = null;
        leaveDecision = null;
        const browserEntry = parseEntry(history.state);
        const sequence = browserEntry?.sequence ?? activeSequence ?? 0;
        activeScreen = target;
        activeSequence = sequence;
        history.replaceState(entry(sequence, target), '');
        return true;
      },

      async back(fallback = fallbackScreen) {
        if (activeSequence > 0) {
          history.back();
          return true;
        }
        const target = normalizeScreen(fallback);
        if (!target) return false;
        return this.navigate(target);
      },
      captureContext: () => ({
        revision: navigationRevision,
        sequence: activeSequence,
        screen: normalizeScreen(activeScreen),
      }),
      isCurrentContext(context) {
        return Boolean(context)
          && context.revision === navigationRevision
          && context.sequence === activeSequence
          && screensEqual(normalizeScreen(context.screen), activeScreen);
      },
      currentScreen: () => activeScreen,
      currentSequence: () => activeSequence,
    };
  }

  return { createController, normalizeScreen };
}));
