/**
 * Shrink a phone photo before it is uploaded or queued offline (review of
 * 30 Nov 2026, Dr Rupal: "we will have to keep that pixel low … only that low
 * quality photo can get uploaded … if the application can automatically adjust
 * it, that would be one less step for them"). A weighing-scale display stays
 * readable at 1280 px; a 3–5 MB camera photo becomes ~150–300 KB, which also
 * matters offline, where the photo waits on the phone until there is network.
 */
export const PHOTO_MAX_SIDE = 1280;
export const PHOTO_QUALITY = 0.72;

const toBlob = (canvas: HTMLCanvasElement, quality: number): Promise<Blob | null> =>
  new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', quality));

/** The photo as a smaller JPEG; the original whenever shrinking fails or would not help. */
export async function shrinkPhoto(file: File, maxSide = PHOTO_MAX_SIDE, quality = PHOTO_QUALITY): Promise<File> {
  if (!file.type.startsWith('image/') || typeof createImageBitmap !== 'function') return file;
  try {
    // 'from-image' honours the camera's rotation, so a portrait photo stays upright.
    const bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' });
    const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    const ctx = canvas.getContext('2d');
    if (!ctx) return file;
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close();
    const blob = await toBlob(canvas, quality);
    if (!blob || blob.size >= file.size) return file;
    const name = file.name.replace(/\.[^.]+$/, '') || 'photo';
    return new File([blob], `${name}.jpg`, { type: 'image/jpeg', lastModified: file.lastModified });
  } catch {
    return file;
  }
}
