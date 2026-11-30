import { useEffect, useState } from "react";
import { NATIVE_API_KEY, normalizeApiBase, useApp } from "../state/AppContext.jsx";
import { apiMessage, normalizeApiError } from "../lib/messages.js";
import { ModeBadge, Notice, TopBar } from "../components/ui.jsx";
import { NICKNAME_MAX, PASSWORD_MAX, PASSWORD_MIN, nicknameProblem, passwordProblem } from "../lib/validation.js";

// 로그인·회원가입. (회원 기능의 세부 화면은 4번 담당 범위이며 여기서는 앱 진입에 필요한 최소만 둔다.)

export default function Login({ onAdminLogin }) {
  const { login, register, api, config, saver, rememberLogin, setRememberLogin } = useApp();
  const [mode, setMode] = useState("login");
  const [nickname, setNickname] = useState(config.mock ? "새벽러너" : "");
  const [password, setPassword] = useState(config.mock ? "Dawn-runner-2026" : "");
  const [passwordConfirm, setPasswordConfirm] = useState("");
  const [university, setUniversity] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = saver.getState().pending;
  const registering = mode === "register";
  const nicknameHint = registering && nickname ? nicknameProblem(nickname) : "";
  const passwordHint = registering && password ? passwordProblem(password, nickname) : "";
  const confirmMismatch = registering && passwordConfirm.length > 0 && passwordConfirm !== password;

  const switchMode = (next) => {
    setMode(next);
    setError("");
    setPasswordConfirm("");
  };

  const submit = async (event) => {
    event.preventDefault();
    if (busy) return;
    setError("");
    if (registering) {
      const problem = nicknameProblem(nickname) || passwordProblem(password, nickname) ||
        (password !== passwordConfirm ? "비밀번호 확인이 일치하지 않아요." : "") ||
        (!university ? "소속 대학을 선택해 주세요." : "");
      if (problem) {
        setError(problem);
        return;
      }
    }
    setBusy(true);
    try {
      const name = nickname.trim();
      if (registering) {
        await register(name, password, university.id);
        return;
      }
      if (!config.mock && name === "admin") {
        let adminError;
        try {
          onAdminLogin(await api.adminLogin(name, password));
          return;
        } catch (error) {
          if (![401, 429].includes(error.status)) throw error;
          adminError = error;
        }
        // Older member accounts can also have this nickname.
        try { await login(name, password); }
        catch (error) { throw adminError.status === 429 && error.status === 401 ? adminError : error; }
      } else {
        await login(name, password);
      }
      // 이동은 App이 로그인 상태를 보고 처리한다 (저장 대기 러닝이 있으면 결과 화면으로).
    } catch (raw) {
      setError(apiMessage(normalizeApiError(raw)));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="screen screen--login">
      <TopBar right={<ModeBadge />} />
      <section className="hero hero--login">
        <div className="kicker">
          <span className="kicker__dot" /> YOUR CAMPUS, YOUR TEAM
        </div>
        <h1>
          혼자 달린 거리가
          <br />
          우리 학교 점수로.
        </h1>
        <p className="muted">개인 러닝 기록이 모여 대학의 점수가 돼요.</p>
      </section>

      {pending && (
        <Notice tone="warn" title="아직 저장하지 않은 러닝이 있어요">
          로그인하면 바로 이어서 저장해요.
        </Notice>
      )}

      <div className="segmented" role="tablist">
        <button type="button" role="tab" aria-selected={mode === "login"} onClick={() => switchMode("login")}>
          로그인
        </button>
        <button type="button" role="tab" aria-selected={registering} onClick={() => switchMode("register")}>
          처음이에요
        </button>
      </div>

      <form className="card form" onSubmit={submit}>
        <label htmlFor="nickname">{registering ? "닉네임" : "아이디"}</label>
        <input
          id="nickname"
          value={nickname}
          onChange={(e) => setNickname(e.target.value)}
          autoComplete="username"
          maxLength={registering ? NICKNAME_MAX : 30}
          aria-invalid={Boolean(nicknameHint)}
          required
        />
        {registering && (
          <p className={nicknameHint ? "form-error" : "hint"}>
            {nicknameHint || "한글·영문·숫자 2~12자 (공백·특수문자 불가)"}
          </p>
        )}
        <label htmlFor="password">비밀번호</label>
        <input
          id="password"
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete={registering ? "new-password" : "current-password"}
          minLength={PASSWORD_MIN}
          maxLength={PASSWORD_MAX}
          aria-invalid={Boolean(passwordHint)}
          required
        />
        {registering && (
          <>
            <p className={passwordHint ? "form-error" : "hint"}>
              {passwordHint || "8~64자, 숫자와 문자를 함께. 다른 사이트와 같은 비밀번호는 피해 주세요."}
            </p>
            <label htmlFor="password-confirm">비밀번호 확인</label>
            <input
              id="password-confirm"
              type="password"
              value={passwordConfirm}
              onChange={(e) => setPasswordConfirm(e.target.value)}
              autoComplete="new-password"
              maxLength={PASSWORD_MAX}
              aria-invalid={confirmMismatch}
              required
            />
            {confirmMismatch && <p className="form-error">비밀번호가 일치하지 않아요.</p>}
            <p className="hint">비밀번호 찾기 기능이 아직 없으니 꼭 기억해 주세요.</p>
            <UniversityPicker value={university} onChange={setUniversity} />
            <p className="hint">가입 후 홈의 학교 인증에서 학생증·합격증을 제출해 주세요. 승인돼야 내 기록이 대학 점수에 반영돼요.</p>
          </>
        )}
        <label className="remember-login">
          <input type="checkbox" checked={rememberLogin} onChange={(e) => setRememberLogin(e.target.checked)} />
          <span>로그인 유지 <small className="hint">(공용 기기에서는 끄세요)</small></span>
        </label>
        {error && <p className="form-error" role="alert">{error}</p>}
        <button type="submit" className="btn btn--primary btn--block" disabled={busy}>
          {busy ? "확인 중…" : registering ? "가입하고 시작하기" : "로그인"}
        </button>
      </form>
      {config.native && !config.mock ? (
        <ServerAddress current={config.apiBase} />
      ) : (
        !config.mock && <p className="foot-note">서버: {config.apiBase}</p>
      )}
    </div>
  );
}

// 앱(안드로이드)에서만 보인다. 터널 주소처럼 서버 주소가 바뀌면 여기서 바꾼다.
function ServerAddress({ current }) {
  const [open, setOpen] = useState(!current);
  const [value, setValue] = useState(current || "https://");
  const [error, setError] = useState("");
  const save = (event) => {
    event.preventDefault();
    const base = normalizeApiBase(value);
    if (!base || !base.startsWith("https://")) {
      setError("https://로 시작하는 서버 주소를 입력해 주세요.");
      return;
    }
    try {
      localStorage.setItem(NATIVE_API_KEY, base);
    } catch {
      setError("주소를 저장하지 못했어요.");
      return;
    }
    window.location.reload();
  };
  if (!open) {
    return (
      <p className="foot-note">
        서버: {current}{" "}
        <button type="button" className="text-button" onClick={() => setOpen(true)}>변경</button>
      </p>
    );
  }
  return (
    <form className="card form" onSubmit={save}>
      <label htmlFor="server-address">서버 주소</label>
      <input id="server-address" type="url" inputMode="url" value={value} autoComplete="off"
        onChange={(e) => setValue(e.target.value)} placeholder="https://○○○.trycloudflare.com" required />
      <p className={error ? "form-error" : "hint"}>{error || "PC에서 phone-test.ps1을 실행하면 나오는 https 주소를 넣어 주세요."}</p>
      <button type="submit" className="btn btn--outline btn--block">저장하고 다시 열기</button>
    </form>
  );
}

function UniversityPicker({ value, onChange }) {
  const { api } = useApp();
  const [query, setQuery] = useState("");
  const [results, setResults] = useState([]);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    setError("");
    setResults([]);
    if (value || query.trim().length < 1) {
      setResults([]);
      return undefined;
    }
    const timer = setTimeout(() => {
      api
        .universities({ q: query.trim() })
        .then((list) => {
          if (!active) return;
          setResults(list.slice(0, 8));
          setError(list.length ? "" : "검색 결과가 없어요.");
        })
        .catch((raw) => active && setError(apiMessage(normalizeApiError(raw))));
    }, 250);
    return () => { active = false; clearTimeout(timer); };
  }, [api, query, value]);

  if (value) {
    return (
      <div className="picked">
        <span>
          <small>소속 대학</small>
          {value.name}
        </span>
        <button type="button" className="btn btn--ghost btn--small" onClick={() => onChange(null)}>
          변경
        </button>
      </div>
    );
  }

  return (
    <div className="picker">
      <label htmlFor="university">소속 대학</label>
      <input
        id="university"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder="학교 이름으로 검색"
        autoComplete="off"
      />
      {results.length > 0 && (
        <ul className="picker__list">
          {results.map((u) => (
            <li key={u.id}>
              <button type="button" onClick={() => onChange(u)}>
                {u.name}
                {u.regions?.length > 0 && <small>{u.regions.slice(0, 2).join(" · ")}</small>}
              </button>
            </li>
          ))}
        </ul>
      )}
      {error && <p className="hint">{error}</p>}
    </div>
  );
}
