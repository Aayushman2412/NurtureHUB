import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { MessageCircle } from 'lucide-react';
import { getMother } from '../../api/mothers';
import type { TriggeredAction } from '../../lib/flowTypes';
import { parseYouTubeId, resolveAssetUrl } from '../../lib/flowGraph';
import { waLink } from '../../lib/whatsapp';
import { useToast } from '../../context/ToastContext';
import { Button } from '../ui';

/** A clip as a link that opens at its start: YouTube by `t=`, an uploaded video by a media fragment. */
const clipLink = (a: TriggeredAction['action']): string | null => {
  if (!a.url) return null;
  const start = a.startSeconds ?? null;
  const yt = parseYouTubeId(a.url);
  if (yt) return `https://youtu.be/${yt}${start ? `?t=${start}` : ''}`;
  const url = resolveAssetUrl(a.url);
  const absolute = url.startsWith('http') ? url : `${window.location.origin}${url}`;
  return start != null ? `${absolute}#t=${start}${a.endSeconds != null ? `,${a.endSeconds}` : ''}` : absolute;
};

/**
 * One tap sends every clip for the points that need work to the MOTHER's
 * WhatsApp (review of 30 Nov 2026, Dr Rupal: "on the top there is a WhatsApp
 * logo … if the health care worker clicks on that, all the clips which show
 * up here go to mother's phone, so that she can watch it at home also"). It
 * opens the learner's own WhatsApp with the message ready; she presses send.
 */
const SendClipsToMother: React.FC<{ motherId: number; actions: TriggeredAction[] }> = ({ motherId, actions }) => {
  const { t } = useTranslation('assessments');
  const { showToast } = useToast();
  const [busy, setBusy] = useState(false);
  const clips = actions
    .filter(a => (a.action.type === 'video' || a.action.type === 'youtube') && a.action.url)
    .map(a => ({ point: a.question, link: clipLink(a.action) }))
    .filter((c): c is { point: string; link: string } => !!c.link);
  if (clips.length === 0) return null;

  const send = async () => {
    // A window opened after an await is blocked as a pop-up: open it on the tap.
    const win = window.open('', '_blank');
    setBusy(true);
    try {
      const mother = await getMother(motherId);
      const text = [
        t('plan.clips.intro', { name: mother.mother_name }),
        ...clips.map((c, i) => `${i + 1}. ${c.point}\n${c.link}`),
      ].join('\n\n');
      const url = waLink(mother.mobile, text);
      if (!url) {
        win?.close();
        showToast(t('plan.clips.noPhone'), 'warning');
        return;
      }
      if (win) win.location.href = url; else window.location.href = url;
    } catch {
      win?.close();
      showToast(t('plan.clips.failed'), 'error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Button variant="outline" fullWidth loading={busy} onClick={() => void send()}
      iconLeft={<MessageCircle className="size-5 text-[#128C7E]" />}>
      {t('plan.clips.send', { count: clips.length })}
    </Button>
  );
};

export default SendClipsToMother;
