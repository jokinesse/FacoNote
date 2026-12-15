// Liaison avec l'extension navigateur « Façonote → D365 » (postMessage dans la page).
import { IS_PREVIEW, PREVIEW_SEND_DISABLED, storageKey } from './preview';
// L'extension range la commande dans le navigateur, puis pré-remplit D365 matière par matière.
// Les groupes envoyés sont rendus tels quels par le backend (route d365-order) : aucun calcul ici.
import { CoilEntry, DEFAULT_MATERIAL, EncodedEntry } from '../types';
import type { CoilArticleChoice } from '../api/types';

export const D365_ORDER_RE = /^CC\d{11}$/;

export interface ExtensionReply {
  source: 'faconote-ext';
  type: 'ACK' | 'ERROR';
  requestId?: string;
  action?: string;
  orderNumber?: string;
  message?: string;
  error?: string;
}

// Envoie un message à l'extension et attend sa réponse (ACK ou ERROR).
export function postToExtension(
  message: Record<string, unknown>,
  version = 1,
  timeoutMs = 3000
): Promise<ExtensionReply> {
  if (IS_PREVIEW) return Promise.reject(new Error(PREVIEW_SEND_DISABLED));
  const requestId = `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  const origin = window.location.origin;
  return new Promise((resolve, reject) => {
    const onMessage = (event: MessageEvent) => {
      if (event.source !== window || event.origin !== origin) return;
      const data = event.data as ExtensionReply | null;
      if (!data || data.source !== 'faconote-ext' || data.requestId !== requestId) return;
      window.clearTimeout(timer);
      window.removeEventListener('message', onMessage);
      resolve(data);
    };
    const timer = window.setTimeout(() => {
      window.removeEventListener('message', onMessage);
      reject(
        new Error(
          "Pas de réponse de l'extension « Façonote → D365 » : est-elle installée et activée dans Edge ? (après installation, actualisez la page)"
        )
      );
    }, timeoutMs);
    window.addEventListener('message', onMessage);
    window.postMessage({ source: 'faconote', version, requestId, ...message }, origin);
  });
}

// --- Sauvegarde de la commande en cours (survit à F5), effacée par « Vider la commande » ---

// v3 : clés de groupe « TYPE · MATIERE · EPAISSEUR » possibles. L'ancien site (v2) ne lit pas v3 :
// en cas de retour arrière, il n'envoie jamais une clé qu'il ne connaît pas.
const KEY_V3 = storageKey('faconote_commande_v3');
const KEY_V2 = storageKey('faconote_commande_v2');
const LEGACY_SHEET_KEY = storageKey('faconote_feuille_dev_piece_v1');

export interface SavedOrder {
  orderNumber: string;
  activeMaterial: string;
  pieces: EncodedEntry[];
  coils: CoilEntry[];
  // Une découpe comptait pour cette commande (ses résultats ne sont pas gardés : après F5, « Découpe à refaire »).
  // Absent (ancienne sauvegarde) = false.
  cutDone?: boolean;
  // Codes AR choisis à la place des codes par défaut (matière + largeur). Absent (ancienne sauvegarde) = aucun choix.
  coilArticles?: CoilArticleChoice[];
}

const isArticleChoice = (e: unknown): e is CoilArticleChoice => {
  if (!e || typeof e !== 'object') return false;
  const x = e as Record<string, unknown>;
  return typeof x.material === 'string' && typeof x.width === 'number' && typeof x.article === 'string' && x.article !== '';
};

const isEntry = (e: unknown): e is EncodedEntry => {
  if (!e || typeof e !== 'object') return false;
  const x = e as Record<string, unknown>;
  return (
    typeof x.id === 'string' &&
    typeof x.dev === 'number' &&
    typeof x.unitLength === 'number' &&
    typeof x.quantity === 'number' &&
    typeof x.evaluatedLength === 'number' &&
    typeof x.matchedBound === 'number' &&
    (x.material === undefined || typeof x.material === 'string')
  );
};

// Pièce : l'ancien drapeau « Feuille seule » (dedicatedSheet) est toujours retiré ; « corniche » ne reste que s'il vaut exactement true.
const cleanPiece = (e: EncodedEntry): EncodedEntry => {
  const { dedicatedSheet: _old, corniche, ...rest } = e as EncodedEntry & { dedicatedSheet?: unknown };
  return corniche === true ? { ...rest, corniche: true } : rest;
};

// Ligne bobine : le lien « cornicheOf » ne reste que s'il désigne une pièce corniche présente. Sinon la ligne devient une bobine ordinaire.
const cleanCoil = (c: CoilEntry, pieces: EncodedEntry[]): CoilEntry => {
  if (typeof c.cornicheOf === 'string' && pieces.some((p) => p.id === c.cornicheOf && p.corniche === true)) return c;
  const { cornicheOf: _drop, ...rest } = c;
  return rest;
};

const isCoilEntry = (e: unknown): e is CoilEntry => {
  if (!e || typeof e !== 'object') return false;
  const x = e as Record<string, unknown>;
  return (
    typeof x.id === 'string' &&
    typeof x.width === 'number' &&
    typeof x.quantity === 'number' &&
    typeof x.unitLength === 'number' &&
    typeof x.totalLength === 'number' &&
    typeof x.material === 'string' &&
    typeof x.isChute === 'boolean' &&
    typeof x.time === 'string'
  );
};

type SaveVersion = 1 | 2 | 3;

interface ParsedSave extends SavedOrder {
  savedAtMs: number;
  version: SaveVersion;
}

// Lit une sauvegarde (v1 : pièces dans « entries », v2 et v3 : pièces et bobines). null si absente ou illisible.
function readSave(key: string, version: SaveVersion): ParsedSave | null {
  const raw = window.localStorage.getItem(key);
  if (!raw) return null;
  try {
    const data = JSON.parse(raw) as Record<string, unknown>;
    const list = version === 1 ? data.entries : data.pieces;
    if (data.version !== version || !Array.isArray(list)) return null;
    const savedAtMs = typeof data.savedAt === 'string' ? Date.parse(data.savedAt) : NaN;
    const pieces = list.filter(isEntry).map(cleanPiece);
    return {
      version,
      orderNumber: typeof data.orderNumber === 'string' ? data.orderNumber : '',
      activeMaterial: typeof data.activeMaterial === 'string' ? data.activeMaterial : '',
      pieces,
      coils: version !== 1 && Array.isArray(data.coils) ? data.coils.filter(isCoilEntry).map((c) => cleanCoil(c, pieces)) : [],
      ...(version !== 1 && data.cutDone === true ? { cutDone: true } : {}),
      ...(version !== 1 && Array.isArray(data.coilArticles) ? { coilArticles: data.coilArticles.filter(isArticleChoice) } : {}),
      savedAtMs: Number.isNaN(savedAtMs) ? 0 : savedAtMs,
    };
  } catch {
    return null;
  }
}

function writeSave(order: SavedOrder): boolean {
  try {
    window.localStorage.setItem(
      KEY_V3,
      JSON.stringify({ version: 3, savedAt: new Date().toISOString(), ...order })
    );
    return true;
  } catch {
    return false;
  }
}

// Chaque saisie porte sa matière : celles des anciennes sauvegardes (sans matière) reçoivent ici,
// une seule fois, la matière active sauvegardée. Plus aucun repli ensuite.
function withMaterials(order: SavedOrder): SavedOrder {
  const fallback = order.activeMaterial || DEFAULT_MATERIAL;
  return {
    ...order,
    activeMaterial: fallback,
    pieces: order.pieces.map((e) => (e.material ? e : { ...e, material: fallback })),
  };
}

function strip(p: ParsedSave): SavedOrder {
  return {
    orderNumber: p.orderNumber,
    activeMaterial: p.activeMaterial,
    pieces: p.pieces,
    coils: p.coils,
    ...(p.cutDone ? { cutDone: true } : {}),
    ...(p.coilArticles && p.coilArticles.length > 0 ? { coilArticles: p.coilArticles } : {}),
  };
}

// Lit la commande : v3, v2 et v1 lues ensemble, la plus récente (savedAt) gagne (un onglet de l'ancien site
// resté ouvert peut avoir écrit une v2 plus récente). À égalité : v3, puis v2, puis v1.
// Si v2 ou v1 gagne, elle est migrée en v3 ; v2 et v1 sont effacées seulement si l'écriture v3 a réussi.
export function loadSavedOrder(): SavedOrder | null {
  try {
    const saves = [readSave(KEY_V3, 3), readSave(KEY_V2, 2), readSave(LEGACY_SHEET_KEY, 1)].filter(
      (s): s is ParsedSave => s !== null
    );
    if (saves.length === 0) return null;
    const winner = saves.reduce((best, s) => (s.savedAtMs > best.savedAtMs ? s : best));
    let result: SavedOrder;
    if (winner.version === 1) {
      // v1 : ses pièces et son n° ; les bobines de la v3 ou v2 la plus récente seulement pour le même n°
      const coilSave = saves.find((s) => s.version !== 1 && s.orderNumber === winner.orderNumber);
      result = {
        orderNumber: winner.orderNumber,
        activeMaterial: winner.activeMaterial,
        pieces: winner.pieces,
        coils: coilSave ? coilSave.coils : [],
        ...(coilSave?.coilArticles && coilSave.coilArticles.length > 0 ? { coilArticles: coilSave.coilArticles } : {}),
      };
    } else {
      result = strip(winner);
    }
    result = withMaterials(result);
    if (winner.version !== 3 && writeSave(result)) {
      window.localStorage.removeItem(KEY_V2);
      window.localStorage.removeItem(LEGACY_SHEET_KEY);
    }
    return result;
  } catch {
    return null;
  }
}

export function saveOrder(order: SavedOrder): void {
  try {
    if (order.pieces.length === 0 && order.coils.length === 0 && !order.orderNumber) {
      clearSavedOrder();
    } else {
      writeSave(order);
    }
  } catch {
    // Stockage indisponible (navigation privée, quota) : la commande reste en mémoire
  }
}

export function clearSavedOrder(): void {
  try {
    window.localStorage.removeItem(KEY_V3);
    window.localStorage.removeItem(KEY_V2);
    window.localStorage.removeItem(LEGACY_SHEET_KEY);
  } catch {
    // ignoré
  }
}
