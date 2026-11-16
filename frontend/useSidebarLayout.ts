import { useEffect, useRef, useState } from 'react';
import { DEFAULT_INSPECTOR_WIDTH, DEFAULT_NAVIGATION_WIDTH, inspectorLimits, inspectorWidth, navigationLimits, navigationWidth } from './sidebarLayout';

const WIDTH_KEY = 'kgb:inspector:width:v1';
const NAVIGATION_WIDTH_KEY = 'kgb:navigation:width:v1';
type Panel = 'navigation' | 'inspector';
function readWidth(key: string, initial: number, minimum: number) {
  try {
    const raw = localStorage.getItem(key);
    if (raw === null) return {value: initial, error: ''}; // An absent preference uses the declared initial width.
    const value = Number(raw);
    if (!Number.isFinite(value) || value < minimum) throw new Error('Invalid saved width');
    return {value, error: ''};
  } catch {
    return {value: initial, error: 'Panel widths could not be restored. Default widths are shown; resize a panel to save a new preference.'};
  }
}
export function useSidebarLayout(fit: () => void) {
  const shellRef = useRef<HTMLDivElement>(null);
  const [stored] = useState(() => ({inspector: readWidth(WIDTH_KEY, DEFAULT_INSPECTOR_WIDTH, 300), navigation: readWidth(NAVIGATION_WIDTH_KEY, DEFAULT_NAVIGATION_WIDTH, 220)}));
  const [viewport, setViewport] = useState(window.innerWidth);
  const [preferred, setPreferred] = useState(stored.inspector.value);
  const [navigationPreferred, setNavigationPreferred] = useState(stored.navigation.value);
  const [preferenceError, setPreferenceError] = useState(stored.inspector.error || stored.navigation.error);
  const [inspectorOpen, setInspectorOpen] = useState(window.innerWidth >= 850);
  const [navigationOpen, setNavigationOpen] = useState(false), [resizing, setResizing] = useState(false);
  const drag = useRef<{panel: Panel; x: number; width: number; next: number; pointer: number; handle: HTMLDivElement} | null>(null);
  const previewFrame = useRef<number | null>(null);
  const navigation = navigationWidth(navigationPreferred, viewport);
  const width = inspectorWidth(preferred, viewport, navigation);
  const fitRef = useRef(fit); fitRef.current = fit;
  const settle = () => requestAnimationFrame(() => requestAnimationFrame(() => fitRef.current()));
  const commit = (panel: Panel, value: number) => {
    (panel === 'navigation' ? setNavigationPreferred : setPreferred)(value);
    try {
      localStorage.setItem(panel === 'navigation' ? NAVIGATION_WIDTH_KEY : WIDTH_KEY, String(value));
      setPreferenceError('');
    } catch {
      setPreferenceError('Panel width could not be saved. Your current width is still active; resize again to retry.');
    }
  };
  // Pointer samples only change CSS and ARIA, once per paint. React and storage receive the final value.
  const applyPreview = () => {
    previewFrame.current = null;
    const start = drag.current, shell = shellRef.current;
    const left = navigationWidth(start?.panel === 'navigation' ? start.next : navigationPreferred, window.innerWidth);
    const right = inspectorWidth(start?.panel === 'inspector' ? start.next : preferred, window.innerWidth, left);
    if (!shell) return;
    shell.style.setProperty('--navigation-width', left + 'px');
    shell.style.setProperty('--inspector-width', right + 'px');
    for (const [selector, value, limits] of [
      ['.navigation-divider', left, navigationLimits(window.innerWidth)],
      ['.inspector-divider', right, inspectorLimits(window.innerWidth, left)],
    ] as const) {
      const handle = shell.querySelector(selector);
      handle?.setAttribute('aria-valuenow', String(Math.round(value)));
      handle?.setAttribute('aria-valuemax', String(Math.round(limits.max)));
    }
  };
  const finishResize = (accept: boolean) => {
    const start = drag.current;
    if (!start) return;
    if (previewFrame.current !== null) cancelAnimationFrame(previewFrame.current);
    previewFrame.current = null;
    if (accept) {applyPreview(); if (start.next !== start.width) commit(start.panel, start.next);}
    drag.current = null;
    if (!accept) applyPreview();
    shellRef.current?.removeAttribute('data-sidebar-resizing');
    shellRef.current?.classList.remove('is-resizing');
    if (start.handle.hasPointerCapture(start.pointer)) start.handle.releasePointerCapture(start.pointer);
    setResizing(false); settle();
  };
  const cancelResize = () => finishResize(false);
  useEffect(() => {
    const resize = () => {cancelResize(); setViewport(window.innerWidth);};
    window.addEventListener('resize', resize);
    return () => window.removeEventListener('resize', resize);
  });
  useEffect(() => () => {if (previewFrame.current !== null) cancelAnimationFrame(previewFrame.current);}, []);
  const showInspector = () => {setInspectorOpen(true); if (viewport < 1200) setNavigationOpen(false); if(viewport >= 850) settle();};
  const showNavigation = () => {setNavigationOpen(true); if (viewport < 850) setInspectorOpen(false);};
  const closeDrawers = () => {setNavigationOpen(false); if (viewport < 850) setInspectorOpen(false);};
  useEffect(() => {
    const escape = (e: KeyboardEvent) => {
      if(e.key !== 'Escape')return;
      if(drag.current){cancelResize();return;}
      setNavigationOpen(false); if(viewport < 850)setInspectorOpen(false);
    };
    window.addEventListener('keydown', escape); return () => window.removeEventListener('keydown', escape);
  });
  // Crossing into the phone layout never opens two drawers at once.
  useEffect(() => {if (viewport < 850) setNavigationOpen(false);}, [viewport < 850]);
  const drawer = navigationOpen && viewport < 1200 ? 'knowledge-navigation' : inspectorOpen && viewport < 850 ? 'topic-inspector' : null;
  useEffect(() => {
    if (!drawer) return;
    const previous = document.activeElement as HTMLElement | null;
    const panel = document.getElementById(drawer);
    const backgrounds = [...document.querySelectorAll<HTMLElement>('.masthead, .main-workspace, ' + (drawer === 'knowledge-navigation' ? '#topic-inspector' : '#knowledge-navigation'))];
    const inertBefore = backgrounds.map(el => el.inert);
    backgrounds.forEach(el => {el.inert = true;});
    const selector = 'button:not(:disabled), input:not(:disabled), select:not(:disabled), [tabindex="0"]';
    const controls = () => [...(panel?.querySelectorAll<HTMLElement>(selector) || [])].filter(el => el.offsetParent !== null);
    controls()[0]?.focus();
    const trap = (e: KeyboardEvent) => {
      if(e.key !== 'Tab')return;
      const elements = controls().filter(el => el.tabIndex >= 0), first = elements[0], last = elements.at(-1);
      if (e.shiftKey && document.activeElement === first) {e.preventDefault(); last?.focus();}
      else if (!e.shiftKey && document.activeElement === last) {e.preventDefault(); first?.focus();}
    };
    document.addEventListener('keydown', trap);
    return () => {document.removeEventListener('keydown', trap); backgrounds.forEach((el,i) => {el.inert = inertBefore[i];}); if(previous?.isConnected)previous.focus();};
  }, [drawer]);
  const separator = (panel: Panel) => {
    const isNavigation = panel === 'navigation';
    const renderedWidth = isNavigation ? navigation : width;
    const limits = isNavigation ? navigationLimits(viewport) : inspectorLimits(viewport, navigation);
    const clamp = (value: number) => Math.max(limits.min, Math.min(limits.max, value));
    return {
      role: 'separator' as const, tabIndex: 0, 'aria-label': isNavigation ? 'Resize knowledge navigation' : 'Resize topic inspector', 'aria-orientation': 'vertical' as const,
      'aria-controls': isNavigation ? 'knowledge-navigation' : 'topic-inspector',
      'aria-valuemin': limits.min, 'aria-valuemax': Math.round(limits.max), 'aria-valuenow': Math.round(renderedWidth),
      onDoubleClick: () => {commit(panel, isNavigation ? DEFAULT_NAVIGATION_WIDTH : DEFAULT_INSPECTOR_WIDTH); settle();},
      onPointerDown: (e: React.PointerEvent<HTMLDivElement>) => {
        if(e.button !== 0 || drag.current)return;
        e.preventDefault(); e.currentTarget.setPointerCapture(e.pointerId);
        drag.current = {panel, x: e.clientX, width: renderedWidth, next: renderedWidth, pointer: e.pointerId, handle: e.currentTarget};
        shellRef.current?.setAttribute('data-sidebar-resizing', 'true');
        shellRef.current?.classList.add('is-resizing');
        setResizing(true);
      },
      onPointerMove: (e: React.PointerEvent<HTMLDivElement>) => {
        const start = drag.current;
        if(start?.panel !== panel || start.pointer !== e.pointerId)return;
        start.next = clamp(start.width + (e.clientX - start.x) * (isNavigation ? 1 : -1));
        if (previewFrame.current === null) previewFrame.current = requestAnimationFrame(applyPreview);
      },
      onPointerUp: (e: React.PointerEvent<HTMLDivElement>) => {
        if(drag.current?.panel !== panel || drag.current.pointer !== e.pointerId)return;
        // Include the release sample even if it arrived before the queued paint.
        drag.current.next = clamp(drag.current.width + (e.clientX - drag.current.x) * (isNavigation ? 1 : -1));
        finishResize(true);
      },
      onPointerCancel: cancelResize,
      onLostPointerCapture: cancelResize,
      onKeyDown: (e: React.KeyboardEvent<HTMLDivElement>) => {
        if (e.key === 'Escape' && drag.current) {cancelResize(); return;}
        if (!['ArrowLeft','ArrowRight','Home','End'].includes(e.key)) return;
        e.preventDefault(); commit(panel, e.key === 'Home' ? limits.min : e.key === 'End' ? limits.max : clamp(renderedWidth + (e.key === 'ArrowRight' ? 20 : -20) * (isNavigation ? 1 : -1))); settle();
      },
    };
  };
  return {shellRef, width, navigationWidth: navigation, preferenceError, inspectorOpen, navigationOpen, resizing, viewport, showInspector, showNavigation, closeDrawers,
    closeInspector: () => {setInspectorOpen(false); settle();},
    closeNavigation: () => setNavigationOpen(false),
    separator: separator('inspector'), navigationSeparator: separator('navigation'),
  };
}
