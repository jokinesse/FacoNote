import React, { useEffect, useRef, useState } from 'react';
import { adminApi, ApiError, ClientSearchResponse } from '../api';
import { useNotify } from './ui';

interface ClientSearchProps {
  adminToken: string;
  onClose: () => void;
  onUnauthorized: () => void;
}

// Recherche d'un client : le backend classe et note, ici on affiche dans l'ordre reçu.
export const ClientSearch: React.FC<ClientSearchProps> = ({ adminToken, onClose, onUnauthorized }) => {
  const notify = useNotify();
  const [query, setQuery] = useState('');
  const [response, setResponse] = useState<ClientSearchResponse | null>(null);
  const [error, setError] = useState('');
  const [active, setActive] = useState(0);
  const panelRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    const q = query.trim();
    if (q.length < 2) {
      setResponse(null);
      setError('');
      return;
    }
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const res = await adminApi.searchClients(adminToken, q, controller.signal);
        if (controller.signal.aborted) return;
        setResponse(res.data);
        setError('');
        setActive(0);
      } catch (e) {
        if (controller.signal.aborted) return;
        if (e instanceof ApiError && e.status === 401) {
          onUnauthorized();
          return;
        }
        setResponse(null);
        setError('Recherche impossible.');
      }
    }, 200);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query, adminToken, onUnauthorized]);

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const onDown = (e: MouseEvent) => {
      const target = e.target as Element;
      if (target.closest?.('[data-clients-toggle]')) return;
      if (panelRef.current && !panelRef.current.contains(target)) onCloseRef.current();
    };
    const onDocKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onCloseRef.current();
      } else if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'k') {
        inputRef.current?.focus();
      }
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onDocKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onDocKey);
      const back =
        previous && previous !== document.body && document.contains(previous)
          ? previous
          : document.querySelector<HTMLElement>('[data-clients-toggle]');
      back?.focus();
    };
  }, []);

  const results = response?.results ?? [];

  const copy = async (nom: string) => {
    try {
      await navigator.clipboard.writeText(nom);
      notify(`Copié : ${nom}`);
    } catch {
      notify('Copie impossible.', 'error');
    }
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown' && results.length > 0) {
      e.preventDefault();
      setActive((i) => (i + 1) % results.length);
    } else if (e.key === 'ArrowUp' && results.length > 0) {
      e.preventDefault();
      setActive((i) => (i - 1 + results.length) % results.length);
    } else if (e.key === 'Enter' && results[active]) {
      e.preventDefault();
      void copy(results[active].nom);
    }
  };

  return (
    <div className="no-print fixed top-14 right-4 sm:right-6 lg:right-8 z-40 w-80 max-w-[calc(100vw-2rem)]">
      <div
        ref={panelRef}
        role="dialog"
        aria-label="Clients"
        onKeyDown={onKeyDown}
        className="bg-white border border-slate-200 rounded-lg shadow-lg p-3"
      >
        <input
          type="text"
          ref={inputRef}
          autoFocus
          role="combobox"
          aria-expanded={results.length > 0}
          aria-controls="clients-listbox"
          aria-autocomplete="list"
          aria-activedescendant={results[active] ? `clients-option-${active}` : undefined}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Nom du client…"
          aria-label="Nom du client"
          maxLength={80}
          className="w-full px-3 py-2 border border-slate-300 rounded-md text-sm focus:outline-hidden focus:border-faco-blue"
        />
        {error && <p className="text-xs text-red-600 mt-2">{error}</p>}
        {response && !response.available && (
          <p className="text-xs text-slate-500 mt-2">Liste des clients indisponible sur le serveur.</p>
        )}
        {response && response.available && (
          <div className="mt-2">
            {!response.proche && results.length > 0 && (
              <p className="text-xs text-slate-500 mb-1">Aucun client proche. Les plus ressemblants :</p>
            )}
            <ul id="clients-listbox" role="listbox" aria-label="Clients">
              {results.map((r, i) => (
                <li key={`${r.nom}-${i}`} role="presentation">
                  <button
                    type="button"
                    role="option"
                    id={`clients-option-${i}`}
                    aria-selected={i === active}
                    tabIndex={-1}
                    onClick={() => void copy(r.nom)}
                    onMouseEnter={() => setActive(i)}
                    className={`w-full text-left px-2 py-1.5 rounded-md text-sm cursor-pointer ${
                      i === active ? 'bg-faco-blue/10' : ''
                    }`}
                  >
                    <span className="font-semibold tabular-nums">{r.score} %</span>{' '}
                    <span>{r.nom}</span>
                    {r.alias && <span className="text-xs text-slate-400"> (alias : {r.alias})</span>}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </div>
  );
};
