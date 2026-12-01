/**
 * WhatsApp links. Review of 30 Nov 2026, Dr Rupal: "most of the time we don't
 * call, it's WhatsApp message … once you go on WhatsApp you have the option of
 * calling" — so every contact button in EduPoshan opens a WhatsApp chat with a
 * ready message, sent from the person's own phone (no Meta template needed).
 */

/** "98765 43210" or "+91 98765…" → "919876543210" (India unless a code is given). */
export const toIntl = (phone: string | null | undefined): string | null => {
  const digits = (phone ?? '').replace(/\D/g, '');
  if (digits.length === 10) return `91${digits}`;
  if (digits.length === 12 && digits.startsWith('91')) return digits;
  if (digits.length === 11 && digits.startsWith('0')) return `91${digits.slice(1)}`;
  return digits.length >= 10 ? digits : null;
};

/** A wa.me chat with this number and message; null without a usable number. */
export const waLink = (phone: string | null | undefined, text?: string): string | null => {
  const number = toIntl(phone);
  if (!number) return null;
  return `https://wa.me/${number}${text ? `?text=${encodeURIComponent(text)}` : ''}`;
};
