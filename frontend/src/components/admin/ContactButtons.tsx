import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { MessageCircle } from 'lucide-react';
import { getLearnerContact, type LearnerContact } from '../../api/adminLearners';
import { useToast } from '../../context/ToastContext';
import { waLink } from '../../lib/whatsapp';
import { cn } from '../../utils/cn';

/** Contacts fetched once per page view: a monitor often messages the same learner twice. */
const cache = new Map<number, LearnerContact>();

/**
 * WhatsApp for one learner (review of 29 Nov 2026, for the batch monitors and
 * the call team): it opens the monitor's own WhatsApp with a ready message —
 * sent from her, not from EduPoshan, so it needs no Meta template. No direct
 * Call button any more (review of 30 Nov 2026, Dr Rupal: "even the call should
 * be WhatsApp call only … we can avoid that direct call"): WhatsApp has its own
 * call button. The number is fetched on the tap, so phone numbers are never
 * part of the page's data.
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

  const open = async () => {
    // A window opened after an await is blocked as a pop-up: open it on the tap.
    const win = window.open('', '_blank');
    setBusy(true);
    const c = await contact();
    setBusy(false);
    const text = c ? message({ learner: c.name ?? '', sender: c.sender ?? '', ...(c.sender ? {} : { context: 'team' as const }) }) : '';
    const url = c ? waLink(c.phone, text) : null;
    if (!c || !url) {
      win?.close();
      if (c) showToast(t('contact.noPhone', { name: c.name ?? '' }), 'warning');
      return;
    }
    if (win) win.location.href = url; else window.location.href = url;
  };

  return (
    <span className={cn('inline-flex align-middle', className)}>
      <button type="button" disabled={busy} onClick={() => void open()}
        title={t('contact.whatsapp')} aria-label={t('contact.whatsapp')}
        className="inline-flex size-8 items-center justify-center rounded-md border border-border bg-surface text-[#128C7E] hover:bg-surface-sunken disabled:opacity-50">
        <MessageCircle className="size-4" />
      </button>
    </span>
  );
};

export default ContactButtons;
