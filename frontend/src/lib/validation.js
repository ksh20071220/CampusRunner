// 회원가입·프로필 입력 규칙. 서버(backend/src/auth_api.c)도 같은 규칙으로 다시 검사한다.

export const NICKNAME_MIN = 2;
export const NICKNAME_MAX = 12;
export const PASSWORD_MIN = 8;
export const PASSWORD_MAX = 64;

// 완성형 한글(가-힣), 영문 대소문자, 숫자만 허용한다. (자음·모음 단독, 공백, 특수문자, 이모지 불가)
const NICKNAME_PATTERN = /^[가-힣A-Za-z0-9]+$/;

// 유출 사전에 흔히 들어 있는 비밀번호. 브라우저의 유출 경고를 줄이고 무차별 대입을 어렵게 한다.
const COMMON_PASSWORDS = new Set([
  "password", "password1", "password12", "password123", "password1234", "passw0rd", "p@ssw0rd",
  "12345678", "123456789", "1234567890", "11111111", "00000000", "88888888", "87654321",
  "qwerty123", "qwertyui", "qwer1234", "asdf1234", "zxcv1234", "1q2w3e4r", "1q2w3e4r5t", "q1w2e3r4",
  "abcd1234", "abc12345", "a1234567", "iloveyou", "sunshine", "princess", "football", "baseball",
  "admin123", "welcome1", "letmein1", "dragon12", "monkey12", "test1234", "aa123456", "campusrunner",
]);

export function nicknameProblem(raw) {
  const name = raw.trim();
  if ([...name].length < NICKNAME_MIN || [...name].length > NICKNAME_MAX)
    return `닉네임은 ${NICKNAME_MIN}~${NICKNAME_MAX}자로 입력해 주세요.`;
  if (!NICKNAME_PATTERN.test(name)) return "닉네임은 한글, 영문, 숫자만 사용할 수 있어요. (공백·특수문자 불가)";
  return "";
}

export function passwordProblem(password, nickname = "") {
  if (password.length < PASSWORD_MIN || password.length > PASSWORD_MAX)
    return `비밀번호는 ${PASSWORD_MIN}~${PASSWORD_MAX}자로 입력해 주세요.`;
  // 서버는 UTF-8 128바이트까지 받는다 (한글은 한 글자 3바이트).
  if (new TextEncoder().encode(password).length > 128) return "비밀번호가 너무 길어요. 한글은 영문보다 짧게 입력해 주세요.";
  if (password !== password.trim()) return "비밀번호 앞뒤에는 공백을 넣을 수 없어요.";
  if (!/[0-9]/.test(password) || !/[^0-9]/.test(password)) return "비밀번호에 숫자와 문자를 함께 넣어 주세요.";
  const lower = password.toLowerCase();
  if (COMMON_PASSWORDS.has(lower) || /^(.)\1+$/.test(password))
    return "너무 흔한 비밀번호예요. 유출 목록에 있을 수 있으니 다른 비밀번호를 써 주세요.";
  if (nickname && lower.includes(nickname.trim().toLowerCase()) && nickname.trim().length >= 3)
    return "비밀번호에 닉네임을 넣지 말아 주세요.";
  return "";
}
