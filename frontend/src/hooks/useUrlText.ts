"use client";

import { useCallback, useEffect, useRef, useState } from "react";

/**
 * A text field whose value is kept in the URL (a search, a name filter).
 *
 * Binding the field to the value read back from the URL loses keystrokes: router.replace lands later, and every
 * render in between puts the old URL value back into the field, so the next key is typed into that ("linux-app42"
 * became "2"). Here the field keeps its own text; the URL follows `delay` ms after the last keystroke (at once on
 * blur or Enter), and while the field has the focus the URL is never read back into it. A URL change from outside
 * (Back/Forward, a link, Clear filters) shows in the field while it does not have the focus.
 *
 * `urlValue`: the value the URL holds now; `commit`: writes a value to the URL (the page's own update).
 * Spread `field` on a SearchInput, or use `value`/`onChange`/`onFocus`/`onBlur`/`onKeyDown` on an input.
 */
export function useUrlText(urlValue: string, commit: (value: string) => void, delay = 300) {
  const [text, setText] = useState(urlValue);
  const focused = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // the last value handed to commit: a later URL value that differs came from outside
  const committed = useRef(urlValue);
  const latestCommit = useRef(commit);
  const latestUrl = useRef(urlValue);
  useEffect(() => { latestCommit.current = commit; latestUrl.current = urlValue; });

  const flush = useCallback(() => {
    if (!timer.current) return;
    clearTimeout(timer.current);
    timer.current = null;
    latestCommit.current(committed.current);
  }, []);

  // the URL changed: shown unless the user is typing in the field (then the field is the truth)
  useEffect(() => {
    if (focused.current || timer.current) return;
    committed.current = urlValue;
    setText(urlValue);
  }, [urlValue]);

  // leaving the page: a pending value is not written later into another page's URL
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);

  const onChange = useCallback((value: string) => {
    setText(value);
    committed.current = value;
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => { timer.current = null; latestCommit.current(value); }, delay);
  }, [delay]);

  const onFocus = useCallback(() => { focused.current = true; }, []);
  const onBlur = useCallback(() => {
    focused.current = false;
    if (timer.current) { flush(); return; }
    // the URL was changed from outside while the field had the focus (Back with the keyboard): show it now
    if (latestUrl.current !== committed.current) { committed.current = latestUrl.current; setText(latestUrl.current); }
  }, [flush]);
  const onKeyDown = useCallback((e: React.KeyboardEvent<HTMLInputElement>) => { if (e.key === "Enter") flush(); }, [flush]);

  return { value: text, onChange, onFocus, onBlur, onKeyDown, flush, field: { value: text, onChange, onFocus, onBlur, onKeyDown } };
}
