export const DEVICE_MACHINE_CODE_STORAGE_KEY = 'dsa:device-machine-code';
const MACHINE_CODE_PATTERN = /^STOCK(?:-[A-F0-9]{6})+$/;

let cachedMachineCode = '';

function generateMachineCode(): string {
  const bytes = new Uint8Array(18);
  if (globalThis.crypto?.getRandomValues) {
    globalThis.crypto.getRandomValues(bytes);
  } else {
    for (let index = 0; index < bytes.length; index += 1) {
      bytes[index] = Math.floor(Math.random() * 256);
    }
  }
  const digest = Array.from(bytes, (value) => value.toString(16).padStart(2, '0'))
    .join('')
    .toUpperCase();
  const groups = digest.match(/.{1,6}/g) ?? [];
  return `STOCK-${groups.join('-')}`;
}

export function getDeviceMachineCode(): string {
  if (cachedMachineCode) {
    return cachedMachineCode;
  }
  if (typeof window === 'undefined') {
    return '';
  }
  try {
    const existing = window.localStorage
      .getItem(DEVICE_MACHINE_CODE_STORAGE_KEY)
      ?.trim()
      .toUpperCase() ?? '';
    if (MACHINE_CODE_PATTERN.test(existing)) {
      cachedMachineCode = existing;
      return cachedMachineCode;
    }
    const generated = generateMachineCode();
    window.localStorage.setItem(DEVICE_MACHINE_CODE_STORAGE_KEY, generated);
    cachedMachineCode = generated;
    return cachedMachineCode;
  } catch {
    cachedMachineCode = generateMachineCode();
    return cachedMachineCode;
  }
}

export function setDeviceMachineCode(value: string): string {
  const clean = String(value || '').trim().toUpperCase();
  if (!MACHINE_CODE_PATTERN.test(clean)) {
    return getDeviceMachineCode();
  }
  cachedMachineCode = clean;
  try {
    window.localStorage.setItem(DEVICE_MACHINE_CODE_STORAGE_KEY, clean);
  } catch {
    // Keep the in-memory identity when browser storage is unavailable.
  }
  return clean;
}

export function rotateDeviceMachineCode(): string {
  const generated = generateMachineCode();
  cachedMachineCode = generated;
  try {
    window.localStorage.setItem(DEVICE_MACHINE_CODE_STORAGE_KEY, generated);
  } catch {
    // Keep the in-memory identity when browser storage is unavailable.
  }
  return generated;
}

export function resetDeviceMachineCodeForTests(): void {
  cachedMachineCode = '';
}
