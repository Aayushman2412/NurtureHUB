/**
 * Renders a single `FlatField` (from a flat form definition) as an input.
 *
 * Pure presentation + local upload handling: visibility, validation and the
 * submission payload all live in `lib/flatForm.ts`. Choice fields hold option
 * *values*; `checkbox` holds `string[]`, everything else a `string`.
 */

import React, { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ImagePlus, Loader2, X } from 'lucide-react';
import { Checkbox, DateInput, Field, Input, Radio, Select } from '../ui';
import { inputClasses } from '../ui/Input';
import { uploadLearnerMedia } from '../../api/forms';
import { isNetworkError } from '../../offline/submit';
import { discardQueuedMedia, enqueue, getMedia, storeMedia, OFFLINE_MEDIA_PREFIX } from '../../offline/queue';
import { cn } from '../../utils/cn';
import { resolveAssetUrl } from '../../lib/flowGraph';
import type { FlatField } from '../../lib/flowTypes';
import { isExclusiveOption, OTHER_OPTION_VALUE } from '../../lib/flowTypes';
import { useToast } from '../../context/ToastContext';
import { shrinkPhoto } from '../../lib/shrinkPhoto';

export interface FlatFieldInputProps {
  field: FlatField;
  value: string | string[];
  onChange: (value: string | string[]) => void;
  error?: string;
  disabled?: boolean;
  /** Child's DOB (ISO) — lower bound for `notBeforeDob` date fields. */
  dobIso?: string | null;
  /** Today (ISO) — upper bound for `noFuture` date fields. */
  todayIso: string;
  /** Semi-open fields (`allowOther`): the free text typed beside "Other". */
  otherText?: string;
  onOtherTextChange?: (value: string) => void;
  otherError?: string;
  /** The learner left the field — the runner checks the answer then. */
  onBlur?: () => void;
  /** The runner shows the question itself (one question per screen). */
  hideLabel?: boolean;
}

const asString = (v: string | string[]): string => (Array.isArray(v) ? '' : v);
const asArray = (v: string | string[]): string[] => (Array.isArray(v) ? v : v ? [v] : []);

const FlatFieldInput: React.FC<FlatFieldInputProps> = ({
  field,
  value,
  onChange,
  error,
  disabled,
  dobIso,
  todayIso,
  otherText = '',
  onOtherTextChange,
  otherError,
  onBlur,
  hideLabel = false,
}) => {
  const { t } = useTranslation('assessments');
  const { showToast } = useToast();
  const [uploading, setUploading] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const otherRef = useRef<HTMLInputElement>(null);

  const allowOther = !!field.allowOther;
  const otherPicked = Array.isArray(value)
    ? value.includes(OTHER_OPTION_VALUE)
    : value === OTHER_OPTION_VALUE;

  /** The free-text box that turns a closed list into a semi-open question.
   *  Disabled until "Other" is picked so it reads as belonging to that answer. */
  const otherInput = (indent: boolean) => (
    <div className={cn('mt-1.5', indent && 'ml-6')}>
      <Input
        ref={otherRef}
        aria-label={t('growth.otherSpecify', { label: field.label })}
        placeholder={t('growth.otherPlaceholder')}
        value={otherText}
        error={!!otherError}
        disabled={disabled || !otherPicked}
        onChange={e => onOtherTextChange?.(e.target.value)}
        onBlur={onBlur}
      />
      {otherError && <p className="mt-1 text-xs text-error-500">{otherError}</p>}
    </div>
  );

  /** Picking "Other" should land the caret in the box — one tap, not two. */
  const focusOther = () => window.setTimeout(() => otherRef.current?.focus(), 0);

  const label = (
    <>
      {field.label}
      {!field.required && (
        <span className="ml-1.5 font-normal text-ink-faint">{t('growth.optional')}</span>
      )}
      {field.helpText && (
        <span className="mt-0.5 block text-xs font-normal text-ink-muted">{field.helpText}</span>
      )}
    </>
  );

  /** Same "none of the above" rule as the flow runner: the exclusive option and
   *  the real answers can never be selected together. */
  const toggleCheckbox = (optionValue: string) => {
    const current = asArray(value);
    const options = field.options ?? [];
    if (current.includes(optionValue)) {
      onChange(current.filter(v => v !== optionValue));
      return;
    }
    const picked = options.find(o => o.value === optionValue);
    if (picked && isExclusiveOption(picked)) {
      onChange([optionValue]);
      return;
    }
    const exclusiveValues = new Set(options.filter(isExclusiveOption).map(o => o.value));
    onChange([...current.filter(v => !exclusiveValues.has(v)), optionValue]);
  };

  const handleFile = async (picked: File | undefined) => {
    if (!picked) return;
    setUploading(true);
    // Shrunk on the phone first, online or offline (review of 30 Nov 2026:
    // "if the application can automatically adjust it … one less step").
    const file = await shrinkPhoto(picked);
    try {
      const { url } = await uploadLearnerMedia(file);
      onChange(url);
    } catch (err) {
      // Offline: keep the photo on the device. The answer stores an
      // offline-media marker; the sync queue uploads the blob first and
      // rewrites the marker to the real /uploads/ URL before submitting.
      if (isNetworkError(err)) {
        const mediaId = await storeMedia(file);
        await enqueue({
          kind: 'media',
          label: file.name,
          payload: {},
          tempId: mediaId,
        });
        onChange(`${OFFLINE_MEDIA_PREFIX}${mediaId}`);
        showToast(t('photoQueued', { ns: 'offline' }), 'success');
      } else {
        showToast(t('growth.uploadFailed'), 'error');
      }
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = '';
    }
  };

  const control = () => {
    switch (field.type) {
      case 'textarea':
        return (
          <textarea
            id={field.id}
            className={cn(inputClasses(false, !!error), 'min-h-24 resize-y')}
            placeholder={field.placeholder}
            value={asString(value)}
            disabled={disabled}
            onChange={e => onChange(e.target.value)}
            onBlur={onBlur}
          />
        );

      case 'number':
        // `text` + inputMode keeps the raw string so the decimal-places rule in
        // `flatForm.ts` can inspect exactly what was typed.
        return (
          <Input
            id={field.id}
            type="text"
            inputMode="decimal"
            // The browser must not offer an earlier baby's weight while the
            // next one is typed (review of 14 Nov 2026: "why 7.25 is coming as
            // a suggestion … as a pop-up").
            autoComplete="off"
            placeholder={field.placeholder}
            value={asString(value)}
            error={!!error}
            disabled={disabled}
            onChange={e => onChange(e.target.value)}
            onBlur={onBlur}
          />
        );

      case 'date':
        return (
          <DateInput
            id={field.id}
            value={asString(value)}
            onChange={onChange}
            error={!!error}
            disabled={disabled}
            max={field.noFuture ? todayIso : undefined}
            min={field.notBeforeDob && dobIso ? dobIso.slice(0, 10) : undefined}
            placeholder={field.placeholder}
            onBlur={onBlur}
            today={!/dob|birth|lmp|edd/i.test(field.id)}
          />
        );

      case 'dropdown':
        return (
          <>
            <Select
              id={field.id}
              value={asString(value)}
              error={!!error}
              disabled={disabled}
              onChange={e => {
                onChange(e.target.value);
                if (e.target.value === OTHER_OPTION_VALUE) focusOther();
                else if (otherPicked) onOtherTextChange?.('');
              }}
            >
              <option value="">{field.placeholder || t('growth.selectPlaceholder')}</option>
              {(field.options ?? []).map(o => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
              {allowOther && <option value={OTHER_OPTION_VALUE}>{t('growth.otherOption')}</option>}
            </Select>
            {/* Rendered (disabled) even before "Other" is picked so the printed
                paper form carries a write-on line, like the radio/checkbox ones. */}
            {allowOther && otherInput(false)}
          </>
        );

      case 'radio':
        return (
          <div className="flex flex-col gap-2">
            {(field.options ?? []).map(o => (
              <Radio
                key={o.value}
                name={field.id}
                label={o.label}
                value={o.value}
                disabled={disabled}
                checked={asString(value) === o.value}
                onChange={() => {
                  onChange(o.value);
                  if (otherPicked) onOtherTextChange?.('');
                }}
              />
            ))}
            {allowOther && (
              <div>
                <Radio
                  name={field.id}
                  label={t('growth.otherOption')}
                  value={OTHER_OPTION_VALUE}
                  disabled={disabled}
                  checked={otherPicked}
                  onChange={() => {
                    onChange(OTHER_OPTION_VALUE);
                    focusOther();
                  }}
                />
                {otherInput(true)}
              </div>
            )}
          </div>
        );

      case 'checkbox':
        // "None" goes on top (review of 30 Oct 2026: "it will be good if we
        // shift none onto the top") — one tap for the commonest answer, and it
        // reads as the alternative to everything below it.
        return (
          <div className="flex flex-col gap-2">
            {[...(field.options ?? []).filter(isExclusiveOption), ...(field.options ?? []).filter(o => !isExclusiveOption(o))].map(o => (
              <Checkbox
                key={o.value}
                label={o.label}
                disabled={disabled}
                checked={asArray(value).includes(o.value)}
                onChange={() => toggleCheckbox(o.value)}
              />
            ))}
            {allowOther && (
              <div>
                <Checkbox
                  label={t('growth.otherOption')}
                  disabled={disabled}
                  checked={otherPicked}
                  onChange={() => {
                    toggleCheckbox(OTHER_OPTION_VALUE);
                    if (otherPicked) onOtherTextChange?.('');
                    else focusOther();
                  }}
                />
                {otherInput(true)}
              </div>
            )}
          </div>
        );

      case 'image': {
        const url = asString(value);
        return (
          <div className="flex flex-col gap-2">
            <input
              ref={fileRef}
              type="file"
              accept="image/png,image/jpeg,image/webp"
              className="hidden"
              onChange={e => handleFile(e.target.files?.[0])}
            />
            {url ? (
              <div className="relative w-fit">
                {url.startsWith(OFFLINE_MEDIA_PREFIX) ? (
                  <OfflineMediaPreview mediaId={url.slice(OFFLINE_MEDIA_PREFIX.length)} alt={field.label} />
                ) : (
                <img
                  src={resolveAssetUrl(url)}
                  alt={field.label}
                  className="max-h-48 rounded-lg border border-border object-contain"
                />
                )}
                <button
                  type="button"
                  aria-label={t('growth.removePhoto')}
                  disabled={disabled}
                  onClick={() => {
                    // Removing a queued offline photo also drops its queue
                    // item + blob — an orphaned upload would sync uselessly.
                    if (url.startsWith(OFFLINE_MEDIA_PREFIX)) {
                      void discardQueuedMedia(url.slice(OFFLINE_MEDIA_PREFIX.length));
                    }
                    onChange('');
                  }}
                  className="absolute -right-2 -top-2 flex size-7 cursor-pointer items-center justify-center rounded-full border border-border bg-surface text-ink-muted hover:text-error-500"
                >
                  <X className="size-4" />
                </button>
              </div>
            ) : (
              <button
                type="button"
                disabled={disabled || uploading}
                onClick={() => fileRef.current?.click()}
                className="flex w-fit cursor-pointer items-center gap-2 rounded-lg border border-dashed border-border px-4 py-3 text-sm font-semibold text-ink-muted transition-colors hover:border-primary hover:text-primary-ink disabled:cursor-not-allowed disabled:opacity-60"
              >
                {uploading ? (
                  <Loader2 className="size-4 animate-spin" />
                ) : (
                  <ImagePlus className="size-4" />
                )}
                {uploading ? t('growth.uploading') : t('growth.choosePhoto')}
              </button>
            )}
          </div>
        );
      }

      default: // 'text'
        return (
          <Input
            id={field.id}
            placeholder={field.placeholder}
            value={asString(value)}
            error={!!error}
            disabled={disabled}
            onChange={e => onChange(e.target.value)}
            onBlur={onBlur}
          />
        );
    }
  };

  if (hideLabel) {
    return (
      <div>
        {control()}
        {error && <p className="mt-1.5 text-xs text-error-600 dark:text-error-300">{error}</p>}
      </div>
    );
  }
  return (
    <Field label={label} htmlFor={field.id} error={error}>
      {control()}
    </Field>
  );
};

/** Preview for a photo captured offline: streams the blob out of IndexedDB. */
const OfflineMediaPreview: React.FC<{ mediaId: string; alt: string }> = ({ mediaId, alt }) => {
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => {
    let objectUrl: string | null = null;
    let active = true;
    void getMedia(mediaId).then(media => {
      if (media && active) {
        objectUrl = URL.createObjectURL(media.blob);
        setSrc(objectUrl);
      }
    });
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [mediaId]);
  if (!src) return <div className="h-24 w-32 animate-pulse rounded-lg bg-surface-sunken" />;
  return <img src={src} alt={alt} className="max-h-48 rounded-lg border border-dashed border-amber-500/60 object-contain" />;
};

export default FlatFieldInput;
