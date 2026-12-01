import React, { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { FileSpreadsheet, Upload } from 'lucide-react';
import { adminDownloadFormExcel, adminUploadFormExcel } from '../../../api/forms';
import type { FormKey } from '../../../lib/flowTypes';
import { Button, Modal } from '../../../components/ui';
import { useToast } from '../../../context/ToastContext';

/** The server's 400 detail: a plain message, or a message with the sheet's row problems. */
const problemsOf = (err: unknown): { message: string; problems: string[] } => {
  const detail = (err as { response?: { data?: { detail?: unknown } } }).response?.data?.detail;
  if (detail && typeof detail === 'object' && 'problems' in detail) {
    const d = detail as { message?: string; problems?: string[] };
    return { message: d.message ?? '', problems: d.problems ?? [] };
  }
  return { message: typeof detail === 'string' ? detail : '', problems: [] };
};

/**
 * Edit a step-by-step form as Excel (review of 30 Nov 2026: the team writes the
 * Cuedwell logic in a sheet; uploading it builds the form — questions, options,
 * verdicts, 10-second clips and branching). Download gives the current form as
 * the starting sheet; an upload becomes a NEW version, never the default, so it
 * is reviewed in the builder before learners see it.
 */
const ExcelFormButtons: React.FC<{ formKey: FormKey; onImported: (version: number) => void }> = ({ formKey, onImported }) => {
  const { t } = useTranslation('adminFormBuilder');
  const { showToast } = useToast();
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<{ message: string; problems: string[] } | null>(null);

  const download = async () => {
    try {
      await adminDownloadFormExcel(formKey);
    } catch {
      showToast(t('excel.downloadFailed'), 'error');
    }
  };

  const upload = async (file: File | undefined) => {
    if (!file) return;
    setBusy(true);
    try {
      const v = await adminUploadFormExcel(formKey, file);
      showToast(t('excel.imported', { n: v.version_number }), 'success');
      onImported(v.version_number);
    } catch (err) {
      const p = problemsOf(err);
      setFailed({ message: p.message || t('excel.importFailed'), problems: p.problems });
    } finally {
      setBusy(false);
      if (input.current) input.current.value = '';
    }
  };

  return (
    <>
      <Button variant="outline" iconLeft={<FileSpreadsheet className="size-4" />} onClick={() => void download()}>
        {t('excel.download')}
      </Button>
      <Button variant="outline" iconLeft={<Upload className="size-4" />} loading={busy} onClick={() => input.current?.click()}>
        {t('excel.upload')}
      </Button>
      <input ref={input} type="file" accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        className="hidden" onChange={e => void upload(e.target.files?.[0])} />
      <Modal open={failed != null} onClose={() => setFailed(null)} title={t('excel.problemsTitle')}
        footer={<Button onClick={() => setFailed(null)}>{t('excel.close')}</Button>}>
        <p className="text-sm text-ink">{failed?.message}</p>
        {!!failed?.problems.length && (
          <ul className="mt-3 max-h-80 list-disc space-y-1 overflow-y-auto pl-5 text-sm text-ink">
            {failed.problems.map(p => <li key={p}>{p}</li>)}
          </ul>
        )}
        <p className="mt-3 text-xs text-ink-muted">{t('excel.problemsHint')}</p>
      </Modal>
    </>
  );
};

export default ExcelFormButtons;
