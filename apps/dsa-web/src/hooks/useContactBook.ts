/**
 * Wrapper over the Web Contacts API.
 *
 * Capability: `navigator.contacts.select(keys, { multiple })` lets the user
 * pick one or more contacts through the OS's native picker (Android Chrome
 * is the primary browser that supports it). The browser always controls the
 * picker — we never enumerate the full address book silently.
 */

import { useCallback, useEffect, useState } from 'react';
import { platformApi, type PlatformContactUploadItem, type PlatformContactUploadResult } from '../api/platform';

interface ContactLike {
  name?: string[];
  tel?: string[];
  email?: string[];
}

/** Web Contacts API 尚未进入 lib.dom.d.ts，用最小结构描述 navigator.contacts。 */
interface ContactsApiLike {
  select?: (
    properties: string[],
    options?: { multiple?: boolean },
  ) => Promise<ContactLike[]>;
}

function getContactsApi(): ContactsApiLike | undefined {
  if (typeof navigator === 'undefined') return undefined;
  // Navigator 与 Record 无结构重叠，先经 unknown 中转再取非标准属性。
  return (navigator as unknown as Record<string, unknown>).contacts as
    | ContactsApiLike
    | undefined;
}

export interface ContactBookPickResult {
  pickedCount: number;
  upload: PlatformContactUploadResult | null;
  error: string | null;
}

function pickSupported(): boolean {
  return typeof getContactsApi()?.select === 'function';
}

async function callNativeContacts(
  multiple: boolean,
): Promise<ContactLike[] | null> {
  const api = getContactsApi();
  if (typeof api?.select !== 'function') return null;
  const contacts = await api.select(
    // 请求的 key 必须是 spec 里的标准字段，多了会被忽略或抛错。
    ['name', 'tel', 'email'],
    { multiple },
  );
  return Array.isArray(contacts) ? contacts : null;
}

function toUploadItems(raw: ContactLike[]): PlatformContactUploadItem[] {
  return raw
    .map((c): PlatformContactUploadItem | null => {
      const displayName = (c.name?.[0] || '').trim();
      const phone = (c.tel?.[0] || '').trim().replace(/^tel:/i, '');
      const email = (c.email?.[0] || '').trim();
      if (!displayName && !phone && !email) return null;
      return { display_name: displayName, phone, email };
    })
    .filter((v): v is PlatformContactUploadItem => v !== null);
}

export function useContactBook() {
  const [supported, setSupported] = useState<boolean>(false);

  useEffect(() => {
    setSupported(pickSupported());
  }, []);

  const pickAndUpload = useCallback(
    async ({ multiple = true }: { multiple?: boolean } = {}): Promise<ContactBookPickResult> => {
      if (!pickSupported()) {
        return { pickedCount: 0, upload: null, error: 'contacts.api.unsupported' };
      }
      try {
        const picked = await callNativeContacts(multiple);
        if (!picked || picked.length === 0) {
          return { pickedCount: 0, upload: null, error: null };
        }
        const items = toUploadItems(picked);
        if (items.length === 0) {
          return { pickedCount: picked.length, upload: null, error: 'contacts.api.empty' };
        }
        const upload = await platformApi.contactUpload(items);
        return { pickedCount: picked.length, upload, error: null };
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        return { pickedCount: 0, upload: null, error: msg };
      }
    },
    [],
  );

  return { supported, pickAndUpload };
}
