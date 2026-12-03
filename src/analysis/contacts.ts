import { existsSync, readFileSync } from 'node:fs';

// The clinician's own addresses and names, and the contacts that map to a
// priority category. These identify real people, so they are never committed:
// the App reads them at startup from contacts.json in its data folder (see
// contacts.example.json for the format). Redaction turns them into
// non-identifying role placeholders; the directory itself is never sent to the
// model. Without the file, redaction still aliases every sender and name it
// finds, but cannot recognize the clinician's own names or the known contacts.

export const CONTACTS_FILE = 'contacts.json';

export type ContactRole =
  | 'pr-contact'
  | 'foundation-contact'
  | 'important-contact'
  | 'practice-sender'
  | 'university-sender'
  | 'educational-sender';

export const ROLE_LABELS: Record<ContactRole, string> = {
  'pr-contact': 'public-relations contact',
  'foundation-contact': 'community foundation contact',
  'important-contact': 'important contact (category not supplied)',
  'practice-sender': "sender from the clinician's practice domain (not necessarily PR)",
  'university-sender': 'sender from the university domain',
  'educational-sender': 'sender from an educational (.edu) domain',
};

/** Roles a contact entry in contacts.json may have; the sender roles come from domains. */
const CONTACT_ROLES: ContactRole[] = ['pr-contact', 'foundation-contact', 'important-contact'];

export interface ContactDirectory {
  /** The clinician's own addresses; replaced with [CLINICIAN_EMAIL]. */
  clinicianAddresses: string[];
  /** Ways the clinician's name is written, e.g. "Alex Rivera", "Alex", "Rivera"; replaced with [CLINICIAN]. */
  clinicianNames: string[];
  /** Known contacts by exact address. */
  contacts: { address: string; role: ContactRole }[];
  /** Names that identify a known contact in message text. */
  contactNames: { name: string; role: ContactRole }[];
  /** The practice's email domains (messages from them are not necessarily PR). */
  practiceDomains: string[];
  /** The university's email domains (a .edu domain alone is not evidence of the university). */
  universityDomains: string[];
}

export const EMPTY_DIRECTORY: ContactDirectory = {
  clinicianAddresses: [],
  clinicianNames: [],
  contacts: [],
  contactNames: [],
  practiceDomains: [],
  universityDomains: [],
};

const TITLES = String.raw`(?:(?:Dr|Prof|Professor|Ms|Mrs|Mr)\.?\s+)?`;
const NEVER_MATCHES = /(?!)/g;

interface CompiledDirectory {
  clinicianAddresses: Set<string>;
  clinicianNamePattern: RegExp;
  addresses: Map<string, ContactRole>;
  contactNames: { pattern: RegExp; role: ContactRole }[];
  practiceDomains: string[];
  universityDomains: string[];
}

let current: CompiledDirectory = compile(EMPTY_DIRECTORY);

/** Replaces the active directory. Called once at startup, and by tests. */
export function setContactDirectory(directory: ContactDirectory): void {
  current = compile(directory);
}

/**
 * Reads contacts.json. A missing file gives an empty directory; a file that
 * exists but cannot be used is an error, so the caller can say so instead of
 * silently redacting less.
 */
export function loadContactDirectory(filePath: string): ContactDirectory {
  if (!existsSync(filePath)) return EMPTY_DIRECTORY;
  return parseContactDirectory(JSON.parse(readFileSync(filePath, 'utf8')));
}

export function parseContactDirectory(raw: unknown): ContactDirectory {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw new Error('contacts.json must be a JSON object');
  const value = raw as Record<string, unknown>;
  const strings = (key: string): string[] => {
    const list = value[key] ?? [];
    if (!Array.isArray(list) || list.some((item) => typeof item !== 'string' || !item.trim())) {
      throw new Error(`contacts.json: "${key}" must be a list of non-empty strings`);
    }
    return list.map((item: string) => item.trim());
  };
  const entries = <K extends string>(key: string, field: K): ({ role: ContactRole } & Record<K, string>)[] => {
    const list = value[key] ?? [];
    if (!Array.isArray(list)) throw new Error(`contacts.json: "${key}" must be a list`);
    return list.map((item) => {
      const entry = item as Record<string, unknown>;
      const text = entry?.[field];
      if (typeof text !== 'string' || !text.trim() || !CONTACT_ROLES.includes(entry.role as ContactRole)) {
        throw new Error(`contacts.json: each "${key}" entry needs "${field}" and a role of ${CONTACT_ROLES.join(', ')}`);
      }
      return { [field]: text.trim(), role: entry.role as ContactRole } as { role: ContactRole } & Record<K, string>;
    });
  };
  return {
    clinicianAddresses: strings('clinicianAddresses'),
    clinicianNames: strings('clinicianNames'),
    contacts: entries('contacts', 'address'),
    contactNames: entries('contactNames', 'name'),
    practiceDomains: strings('practiceDomains'),
    universityDomains: strings('universityDomains'),
  };
}

function compile(directory: ContactDirectory): CompiledDirectory {
  return {
    clinicianAddresses: new Set(directory.clinicianAddresses.map((a) => a.toLowerCase())),
    clinicianNamePattern: namePattern(directory.clinicianNames),
    addresses: new Map(directory.contacts.map((c) => [c.address.toLowerCase(), c.role])),
    contactNames: directory.contactNames.map(({ name, role }) => ({ pattern: namePattern([name]), role })),
    practiceDomains: directory.practiceDomains.map((d) => d.toLowerCase()),
    universityDomains: directory.universityDomains.map((d) => d.toLowerCase()),
  };
}

/** Matches any of the names (longest first), with an optional title, as whole words; spaces match any whitespace. */
function namePattern(names: string[]): RegExp {
  if (names.length === 0) return NEVER_MATCHES;
  const alternatives = [...names]
    .sort((a, b) => b.length - a.length)
    .map((name) => name.split(/\s+/).map(escapeRegExp).join(String.raw`\.?\s+`));
  return new RegExp(String.raw`\b${TITLES}(?:${alternatives.join('|')})\b`, 'gi');
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function inDomain(domain: string, domains: string[]): boolean {
  return domains.some((d) => domain === d || domain.endsWith(`.${d}`));
}

export function isClinicianAddress(address: string): boolean {
  return current.clinicianAddresses.has(address.toLowerCase());
}

/** A fresh global regex for the clinician's names (never matches when none are configured). */
export function clinicianNamePattern(): RegExp {
  return new RegExp(current.clinicianNamePattern.source, 'gi');
}

/** Fresh global regexes for known contacts' names. */
export function knownContactNames(): { pattern: RegExp; role: ContactRole }[] {
  return current.contactNames.map(({ pattern, role }) => ({ pattern: new RegExp(pattern.source, 'gi'), role }));
}

/** Role hint for a sender address, or null when nothing is known. */
export function roleForAddress(address: string): ContactRole | null {
  const lower = address.toLowerCase();
  const known = current.addresses.get(lower);
  if (known) return known;
  const domain = lower.split('@')[1] ?? '';
  if (inDomain(domain, current.practiceDomains)) return 'practice-sender';
  if (inDomain(domain, current.universityDomains)) return 'university-sender';
  if (domain.endsWith('.edu')) return 'educational-sender';
  return null;
}
