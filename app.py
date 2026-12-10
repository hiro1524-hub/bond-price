import io
from pathlib import Path
from datetime import datetime, timedelta

import requests
import pandas as pd
import streamlit as st

st.set_page_config(page_title="회사채 조회", page_icon="📈", layout="centered")

BASE = "https://apis.data.go.kr/1160100/service"
KEY = st.secrets.get("DATA_GO_KR_KEY", "")
DATA_DIR = Path(__file__).parent / "data"


# ═════════ 공공데이터 API (장내 시세) ═════════
def call_api(path: str, params: dict) -> list:
    p = {"serviceKey": KEY, "resultType": "json", "pageNo": 1, **params}
    r = requests.get(f"{BASE}/{path}", params=p, timeout=20)
    try:
        body = r.json()["response"]["body"]
    except (ValueError, KeyError):
        raise RuntimeError(f"API 응답 오류: {r.text[:300]}")
    items = body.get("items") or {}
    if isinstance(items, str):
        return []
    item = items.get("item", [])
    return item if isinstance(item, list) else [item]


@st.cache_data(ttl=6 * 3600)
def get_bonds(company: str) -> list:
    items = call_api("GetBondIssuInfoService/getBondBasiInfo",
                     {"numOfRows": 1000, "bondIssurNm": company})
    today = datetime.today().strftime("%Y%m%d")
    latest = {}
    for b in items:
        isin = b.get("isinCd")
        if not isin or b.get("bondExprDt", "0") < today:
            continue
        if isin not in latest or b.get("basDt", "") > latest[isin].get("basDt", ""):
            latest[isin] = b
    return sorted(latest.values(), key=lambda x: x.get("bondExprDt", ""))


@st.cache_data(ttl=6 * 3600)
def get_prices(isin: str, days: int = 30) -> list:
    start = (datetime.today() - timedelta(days=days)).strftime("%Y%m%d")
    items = call_api("GetBondSecuritiesInfoService/getBondPriceInfo",
                     {"numOfRows": 100, "isinCd": isin, "beginBasDt": start})
    return sorted(items, key=lambda x: x.get("basDt", ""))


def fmt_date(d):
    return f"{d[:4]}.{d[4:6]}.{d[6:]}" if d and len(d) == 8 else "-"


# ═════════ 엑셀/CSV 파일 읽기 공통 ═════════
HEADER_HINTS = "종목|일자|수익률|단가|발행|만기|거래"


def tidy(df: pd.DataFrame) -> pd.DataFrame:
    """다단 헤더 평탄화 + 제목줄이 위에 있는 파일의 헤더 자동 탐지"""
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [" ".join(str(c) for c in col if "Unnamed" not in str(c)).strip()
                      for col in df.columns]
    df.columns = [str(c).strip() for c in df.columns]
    if sum("Unnamed" in c for c in df.columns) > len(df.columns) / 2:
        for i in range(min(15, len(df))):
            row = df.iloc[i].astype(str).str.strip()
            if row.str.contains(HEADER_HINTS).sum() >= 2:
                df.columns = row
                df = df.iloc[i + 1:].reset_index(drop=True)
                break
    return df.dropna(how="all")


@st.cache_data(show_spinner=False)
def read_table(data: bytes, name: str) -> pd.DataFrame:
    ext = name.lower().rsplit(".", 1)[-1]
    if ext == "csv":
        for enc in ("utf-8-sig", "cp949"):
            try:
                return tidy(pd.read_csv(io.BytesIO(data), encoding=enc))
            except UnicodeDecodeError:
                continue
    else:
        try:
            return tidy(pd.read_excel(io.BytesIO(data)))
        except Exception:
            # 사이트에서 받은 .xls가 실제로는 HTML 표인 경우
            for enc in ("utf-8", "cp949", "euc-kr"):
                try:
                    tables = pd.read_html(io.StringIO(data.decode(enc)))
                    return tidy(max(tables, key=len))
                except Exception:
                    continue
    raise ValueError(f"'{name}' 파일을 읽을 수 없습니다")


def load_source(folder: str, uploads) -> pd.DataFrame:
    """GitHub data/폴더의 파일 + 화면에서 업로드한 파일을 합침"""
    frames, errors = [], []
    path = DATA_DIR / folder
    files = [(p.read_bytes(), p.name) for p in sorted(path.glob("*"))
             if p.suffix.lower() in (".csv", ".xls", ".xlsx")] if path.exists() else []
    files += [(u.getvalue(), u.name) for u in (uploads or [])]
    for data, name in files:
        try:
            df = read_table(data, name)
            df["출처파일"] = name
            frames.append(df)
        except ValueError as e:
            errors.append(str(e))
    for e in errors:
        st.warning(e)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True).drop_duplicates()


def filter_company(df: pd.DataFrame, terms: list) -> pd.DataFrame:
    if df.empty:
        return df
    text = df.astype(str)
    mask = pd.Series(False, index=df.index)
    for t in terms:
        mask |= text.apply(lambda c: c.str.contains(t, case=False, regex=False, na=False)).any(axis=1)
    return df[mask]


def find_col(df: pd.DataFrame, keywords: list):
    for k in keywords:
        for c in df.columns:
            if k in c:
                return c
    return None


def to_num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.astype(str).str.replace(",", "").str.strip(), errors="coerce")


def show_trades(df: pd.DataFrame, label: str):
    """표 + 요약 + 수익률 차트 (컬럼명 자동 탐지)"""
    date_c = find_col(df, ["거래일", "체결일", "일자", "기준일", "발행일"])
    yld_c = find_col(df, ["수익률", "금리"])
    prc_c = find_col(df, ["단가", "가격"])
    name_c = find_col(df, ["종목명", "종목"])

    if date_c:
        df = df.assign(_d=pd.to_datetime(df[date_c].astype(str).str.replace(r"[./]", "-", regex=True),
                                         errors="coerce")).sort_values("_d", ascending=False)

    st.subheader(f"{label} {len(df)}건")
    if date_c and df["_d"].notna().any():
        c1, c2 = st.columns(2)
        c1.metric("최근 일자", df["_d"].max().strftime("%Y.%m.%d"))
        if yld_c:
            last_y = to_num(df[yld_c]).dropna()
            if not last_y.empty:
                c2.metric("최근 수익률(%)", f"{last_y.iloc[0]:.3f}")

    st.dataframe(df.drop(columns=["_d"], errors="ignore"), hide_index=True, use_container_width=True)

    if date_c and (yld_c or prc_c) and df["_d"].notna().sum() >= 2:
        chart = df.assign(값=to_num(df[yld_c or prc_c]))
        if name_c and chart[name_c].nunique() > 1:
            pick = st.selectbox(f"{label} 차트 종목", sorted(chart[name_c].dropna().unique()),
                                key=f"pick_{label}")
            chart = chart[chart[name_c] == pick]
        st.caption(f"📈 {yld_c or prc_c} 추이")
        st.line_chart(chart.dropna(subset=["_d", "값"]), x="_d", y="값")


# ═════════ 탭 화면 ═════════
def render_listed(company: str):
    if not KEY:
        st.error("Secrets에 DATA_GO_KR_KEY가 없습니다.")
        return
    try:
        with st.spinner("채권 목록을 불러오는 중..."):
            bonds = get_bonds(company)[:20]
    except RuntimeError as e:
        st.error(str(e))
        return
    if not bonds:
        st.warning(f"'{company}'의 만기 전 회사채를 찾지 못했습니다. 다른 표기로도 시도해 보세요.")
        return

    rows = []
    bar = st.progress(0, text="시세 조회 중...")
    for i, b in enumerate(bonds):
        prices = get_prices(b["isinCd"])
        last = prices[-1] if prices else None
        rows.append({
            "종목명": b.get("isinCdNm") or b["isinCd"],
            "만기": fmt_date(b.get("bondExprDt")),
            "표면금리(%)": b.get("bondSrfcInrt"),
            "최근가(원)": last.get("clprPrc") if last else "거래 없음",
            "수익률(%)": last.get("clprBnfRt") if last else "-",
            "기준일": fmt_date(last.get("basDt")) if last else "-",
            "ISIN": b["isinCd"],
        })
        bar.progress((i + 1) / len(bonds), text="시세 조회 중...")
    bar.empty()

    st.subheader(f"만기 전 회사채 {len(rows)}건")
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)

    traded = [r for r in rows if r["최근가(원)"] != "거래 없음"]
    if traded:
        pick = st.selectbox("추이 차트 보기", traded, format_func=lambda r: r["종목명"])
        df = pd.DataFrame(get_prices(pick["ISIN"]))
        df["날짜"] = pd.to_datetime(df["basDt"], format="%Y%m%d")
        df["수익률"] = pd.to_numeric(df.get("clprBnfRt"), errors="coerce")
        st.line_chart(df, x="날짜", y="수익률")
    else:
        st.info("최근 30일간 장내 거래된 종목이 없습니다.")


def render_file_tab(folder: str, label: str, terms: list, guide: str):
    with st.expander("📥 데이터 파일 넣는 방법"):
        st.markdown(guide)
    uploads = st.file_uploader(f"{label} 파일 업로드 (xls·xlsx·csv, 여러 개 가능)",
                               type=["xls", "xlsx", "csv"], accept_multiple_files=True,
                               key=f"up_{folder}")
    df = load_source(folder, uploads)
    if df.empty:
        st.info("불러온 파일이 없습니다. 위 안내에 따라 파일을 넣어 주세요.")
        return
    hit = filter_company(df, terms)
    if hit.empty:
        st.warning(f"파일 {df['출처파일'].nunique()}개(총 {len(df)}행)에서 "
                   f"'{', '.join(terms)}' 관련 내역을 찾지 못했습니다.")
        return
    show_trades(hit, label)


# ═════════ 메인 ═════════
st.title("📈 회사채 조회")
company = st.text_input("회사명", placeholder="예: SK하이닉스").strip()
alias = st.text_input("추가 검색어 (쉼표로 구분, 선택)",
                      placeholder="예: 에스케이하이닉스, SK하이닉스유동화").strip()

if company:
    terms = [company] + [a.strip() for a in alias.split(",") if a.strip()]
    tab1, tab2, tab3 = st.tabs(["장내 시세", "장외 거래 (금투협)", "유동화증권 (SEIBro)"])

    with tab1:
        render_listed(company)

    with tab2:
        render_file_tab("kofia", "장외 거래", terms, """
1. PC 브라우저에서 **bond.kofia.or.kr** 접속
2. 장외 거래내역 메뉴(종목별/일자별 거래내역 등)에서 기간과 조건을 정해 **조회**
3. **엑셀 다운로드**
4. 아래 업로드 칸에 올리거나, GitHub 저장소의 **`data/kofia/`** 폴더에 올려 두면 계속 사용됩니다
""")

    with tab3:
        render_file_tab("seibro", "유동화증권", terms, """
1. **seibro.or.kr** → 채권 → **유동화증권** 관련 메뉴에서 조회
2. 결과 화면의 **엑셀 다운로드**
3. 아래 업로드 칸에 올리거나, GitHub 저장소의 **`data/seibro/`** 폴더에 올려 두면 계속 사용됩니다

※ 유동화증권의 거래 가격·수익률은 금투협 장외 거래내역에서 '유동화증권'으로 조회해 '장외 거래' 탭에 넣는 것이 더 정확할 수 있습니다.
""")

st.caption("※ 정보 제공 목적이며, 장내 시세는 금융위원회 공공데이터(전 영업일 기준), "
           "장외·유동화증권은 사용자가 내려받은 파일 기준입니다.")
