import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { MessageCircle, Phone } from 'lucide-react';
import { getLearnerContact, type LearnerContact } from '../../api/adminLearners';
import { useToast } from '../../context/ToastContext';
import { cn } from '../../utils/cn';

/** Contacts fetched once per page view: a monitor often messages the same learner twice. */
const cache = new Map<number, LearnerContact>();

/** "98765 43210" or "+91 98765…" → "919876543210" for wa.me and tel: (India unless a code is given). */
const toIntl = (phone: string | null | undefined): string | null => {
  const digits = (phone ?? '').replace(/\D/g, '');
  if (digits.length === 10) return `91${digits}`;
  if (digits.length === 12 && digits.startsWith('91')) return digits;
  if (digits.length === 11 && digits.startsWith('0')) return `91${digits.slice(1)}`;
  return digits.length >= 10 ? digits : null;
};

/**
 * WhatsApp and Call for one learner (review of 29 Nov 2026, for the batch
 * monitors and the call team): WhatsApp opens the monitor's own WhatsApp with
 * a ready message — sent from her, not from EduPoshan, so it needs no Meta
 * template — and Call opens the phone's dialler. The number is fetched on the
 * tap, so phone numbers are never part of the page's data.
 */
const ContactButtons: React.FC<{
  learnerId: number;
  /** The prefilled message, given the learner's and the sender's names. Spread
   *  into t(): `context: 'team'` picks the "this is the EduPoshan team" wording
   *  when the signed-in account has no name to sign with. */
  message: (names: { learner: string; sender: string; context?: 'team' }) => string;
  className?: string;
}> = ({ learnerId, message, className }) => {
  const { t } = useTranslation('masd');
  const { showToast } = useToast();
  const [busy, setBusy] = useState(false);

  const contact = async (): Promise<LearnerContact | null> => {
    const known = cache.get(learnerId);
    if (known) return known;
    try {
      const c = await getLearnerContact(learnerId);
      cache.set(learnerId, c);
      return c;
    } catch {
      showToast(t('contact.loadFailed'), 'error');
      return null;
    }
  };

  const open = async (kind: 'whatsapp' | 'call') => {
    // A window opened after an await is blocked as a pop-up: open it on the tap.
    const win = kind === 'whatsapp' ? window.open('', '_blank') : null;
    setBusy(true);
    const c = await contact();
    setBusy(false);
    const number = toIntl(c?.phone);
    if (!c || !number) {
      win?.close();
      if (c) showToast(t('contact.noPhone', { name: c.name ?? '' }), 'warning');
      return;
    }
    if (kind === 'call') {
      window.location.href = `tel:+${number}`;
      return;
    }
    const text = message({ learner: c.name ?? '', sender: c.sender ?? '', ...(c.sender ? {} : { context: 'team' as const }) });
    const url = `https://wa.me/${number}?text=${encodeURIComponent(text)}`;
    if (win) win.location.href = url; else window.location.href = url;
  };

  const btn = 'inline-flex size-8 items-center justify-center rounded-md border border-border bg-surface hover:bg-surface-sunken disabled:opacity-50';
  return (
    <span className={cn('inline-flex gap-1.5 align-middle', className)}>
      <button type="button" disabled={busy} onClick={() => void open('whatsapp')}
        title={t('contact.whatsapp')} aria-label={t('contact.whatsapp')} className={cn(btn, 'text-[#128C7E]')}>
        <MessageCircle className="size-4" />
      </button>
      <button type="button" disabled={busy} onClick={() => void open('call')}
        title={t('contact.call')} aria-label={t('contact.call')} className={cn(btn, 'text-primary-ink')}>
        <Phone className="size-4" />
      </button>
    </span>
  );
};

export default ContactButtons;
