export const DOCUMENT_TYPES = [
  { value: "student_card", label: "학생증" },
  { value: "admission_letter", label: "합격증" },
  { value: "enrollment_certificate", label: "재학증명서" },
  { value: "other", label: "기타 소속 확인 서류" },
];
export const MAX_PROOF_BYTES = 5 * 1024 * 1024;

export function verificationError(code) {
  return Object.assign(new Error(code), { code, status: 400 });
}

const MAX_EDGE = 2400;
const ACCEPTED_INPUT = /^(image\/|$)/; // 일부 안드로이드 갤러리는 type을 비워서 준다.

function decodeImage(file) {
  if (typeof createImageBitmap === "function") {
    return createImageBitmap(file, { imageOrientation: "from-image" }).catch(() => decodeWithElement(file));
  }
  return decodeWithElement(file);
}

function decodeWithElement(file) {
  return new Promise((resolve, reject) => {
    if (typeof Image !== "function" || typeof URL?.createObjectURL !== "function") { reject(verificationError("invalid_image")); return; }
    const url = URL.createObjectURL(file);
    const image = new Image();
    image.onload = () => { URL.revokeObjectURL(url); resolve(image); };
    image.onerror = () => { URL.revokeObjectURL(url); reject(verificationError("unsupported_image_format")); };
    image.src = url;
  });
}

function canvasToJpeg(canvas, quality) {
  return new Promise((resolve, reject) =>
    canvas.toBlob(blob => (blob ? resolve(blob) : reject(verificationError("proof_read_failed"))), "image/jpeg", quality));
}

/**
 * 휴대폰에서 고른 사진을 서버가 받는 형식으로 맞춘다.
 * - 파일 형식(type)이 비어 있거나 HEIC·WebP여도 브라우저가 열 수 있으면 JPG로 바꾼다.
 * - 긴 변을 2400px로 줄이고 5MiB 이하가 될 때까지 화질을 낮춘다.
 * - 다시 그리면서 촬영 위치(GPS) 등 EXIF 정보가 빠지고, 세로 사진 회전도 바로잡힌다.
 * 변환할 수 없는 환경에서는 원본이 그대로 조건에 맞을 때만 쓴다.
 */
export async function prepareProof(file) {
  if (!file || !file.size) throw verificationError("proof_file_required");
  if (!ACCEPTED_INPUT.test(file.type || "")) throw verificationError("jpeg_or_png_required");
  if (file.size > 40 * 1024 * 1024) throw verificationError("image_too_large");
  let source;
  try {
    source = await decodeImage(file);
  } catch (error) {
    // 디코딩 불가: 원본이 이미 JPG/PNG 조건에 맞으면 그대로 쓴다.
    try {
      const typed = file.type ? file : new File([file], file.name || "proof", { type: sniffType(new Uint8Array(await file.slice(0, 12).arrayBuffer())) });
      return { file: typed, dimensions: await inspectProof(typed) };
    } catch {
      throw error?.code ? error : verificationError("unsupported_image_format");
    }
  }
  const width = source.width, height = source.height;
  if (!width || !height) throw verificationError("invalid_image");
  const scale = Math.min(1, MAX_EDGE / Math.max(width, height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  const context = canvas.getContext("2d");
  context.fillStyle = "#fff"; // PNG 투명 배경이 검게 나오지 않게
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.drawImage(source, 0, 0, canvas.width, canvas.height);
  source.close?.();
  let blob;
  for (const quality of [0.86, 0.76, 0.64, 0.5]) {
    blob = await canvasToJpeg(canvas, quality);
    if (blob.size <= MAX_PROOF_BYTES) break;
  }
  canvas.width = canvas.height = 0;
  const base = (file.name || "proof").replace(/\.[^.]+$/, "") || "proof";
  const converted = new File([blob], `${base}.jpg`, { type: "image/jpeg", lastModified: Date.now() });
  return { file: converted, dimensions: await inspectProof(converted) };
}

function sniffType(bytes) {
  if (bytes[0] === 0x89 && bytes[1] === 0x50 && bytes[2] === 0x4e && bytes[3] === 0x47) return "image/png";
  if (bytes[0] === 0xff && bytes[1] === 0xd8) return "image/jpeg";
  return "";
}

// Reject huge dimensions before handing compressed data to the image decoder.
// The preview's load/error event additionally confirms browser decodability.
export async function inspectProof(file) {
  if (!file || !file.size) throw verificationError("proof_file_required");
  if (file.size > MAX_PROOF_BYTES) throw verificationError("image_too_large");
  if (!["image/jpeg", "image/png"].includes(file.type)) throw verificationError("jpeg_or_png_required");
  const bytes = new Uint8Array(await file.arrayBuffer());
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  let width, height;
  if (file.type === "image/png" && bytes.length >= 24 &&
      [137, 80, 78, 71, 13, 10, 26, 10].every((n, i) => bytes[i] === n) &&
      view.getUint32(8) === 13 && [73, 72, 68, 82].every((n, i) => bytes[12 + i] === n)) {
    width = view.getUint32(16); height = view.getUint32(20);
  } else if (file.type === "image/jpeg" && bytes.length >= 12 && bytes[0] === 255 && bytes[1] === 216) {
    let at = 2;
    while (at + 3 < bytes.length) {
      if (bytes[at++] !== 255) break;
      while (bytes[at] === 255) ++at;
      const marker = bytes[at++];
      if (marker === 0xda || marker === 0xd9) break;
      if ((marker >= 0xd0 && marker <= 0xd7) || marker === 1) continue;
      if (at + 2 > bytes.length) break;
      const length = view.getUint16(at);
      if (length < 2 || at + length > bytes.length) break;
      if ([0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf].includes(marker)) {
        if (length >= 8) { height = view.getUint16(at + 3); width = view.getUint16(at + 5); }
        break;
      }
      at += length;
    }
  }
  if (!width || !height) throw verificationError("invalid_image");
  if (width > 12000 || height > 12000 || width * height > 40000000)
    throw verificationError("proof_dimensions_exceeded");
  return { width, height };
}
