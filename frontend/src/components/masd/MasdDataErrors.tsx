import React from 'react';
import { useTranslation } from 'react-i18next';
import { Wrench } from 'lucide-react';
import type { MasdReport } from '../../api/masd';
import ContactButtons from '../admin/ContactButtons';
import { Section } from '../results/InsightParts';
import { DataTable, Th } from './MasdCharts';

/**
 * Data errors: the cases left out of the outcome analysis for a data-entry
 * problem, by learner, with WhatsApp and Call to get them corrected. Its own
 * page beside Follow-up flags (review of 29 Nov 2026: "can we shift this to a
 * new section … data errors … this is the place where Sheetal, Dipali and the
 * call team will go often").
 */
const MasdDataErrors: React.FC<{ report: MasdReport }> = ({ report }) => {
  const { t } = useTranslation('masd');
  const fixes = report.outcomes.data_fixes;
  return (
    <Section icon={<Wrench />} title={t('outcomes.fixesTitle', { count: fixes.length })} subtitle={t('outcomes.fixesSub')}>
      <p className="mb-3 text-sm text-ink-muted">{t('errors.intro')}</p>
      {fixes.length === 0 ? (
        <p className="text-sm text-ink-muted">{t('outcomes.fixesNone')}</p>
      ) : (
        <DataTable>
          <thead>
            <tr>
              <Th className="text-left">{t('table.learner')}</Th><Th>{t('table.block')}</Th><Th>{t('outcomes.cases')}</Th>
              <Th className="text-left">{t('outcomes.whatToCheck')}</Th><Th>{t('contact.whatsapp')}</Th>
            </tr>
          </thead>
          <tbody>
            {fixes.map(f => {
              const what = Object.entries(f.reasons).map(([k, n]) => `${t(`reasons.${k}`)} (${n})`).join(' · ');
              return (
                <tr key={f.id}>
                  <td className="px-3 py-2 font-medium">{f.name}</td>
                  <td className="px-3 py-2 text-center text-ink-muted">{f.block}</td>
                  <td className="px-3 py-2 text-center tabular-nums">{f.cases}</td>
                  <td className="px-3 py-2 text-xs text-ink-muted">{what}</td>
                  <td className="px-3 py-2 text-center">
                    <ContactButtons learnerId={f.id}
                      message={n => t('contact.msgFix', { ...n, cases: f.cases, what })} />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </DataTable>
      )}
    </Section>
  );
};

export default MasdDataErrors;
