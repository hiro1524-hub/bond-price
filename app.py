import requests
import pandas as pd
import streamlit as st
from datetime import datetime, timedelta

st.set_page_config(page_title="회사채 조회", page_icon="📈", layout="centered")

BASE = "https://apis.data.go.kr/1160100/service"
KEY = st.secrets["DATA_GO_KR_KEY"]   # Streamlit Cloud의 Secrets에서 읽음


def call_api(path: str, params: dict) -> list:
    """공공데이터포털 API 호출 후 item 리스트 반환"""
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


@st.cache_data(ttl=6 * 3600)   # 6시간 캐시
def get_bonds(company: str) -> list:
    """발행인명으로 만기 전 채권 목록 (ISIN 중복 제거)"""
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
    """최근 N일 장내 시세 (날짜 오름차순)"""
    start = (datetime.today() - timedelta(days=days)).strftime("%Y%m%d")
    items = call_api("GetBondSecuritiesInfoService/getBondPriceInfo",
                     {"numOfRows": 100, "isinCd": isin, "beginBasDt": start})
    return sorted(items, key=lambda x: x.get("basDt", ""))


def fmt_date(d):
    return f"{d[:4]}.{d[4:6]}.{d[6:]}" if d and len(d) == 8 else "-"


# ───────── 화면 ─────────
st.title("📈 회사채 조회")
company = st.text_input("회사명", placeholder="예: SK하이닉스").strip()

if company:
    try:
        with st.spinner("채권 목록을 불러오는 중..."):
            bonds = get_bonds(company)[:20]   # 속도를 위해 20개 제한
    except RuntimeError as e:
        st.error(str(e))
        st.stop()

    if not bonds:
        st.warning(f"'{company}'의 만기 전 회사채를 찾지 못했습니다. "
                   "다른 표기(예: 에스케이하이닉스)로도 시도해 보세요.")
        st.stop()

    rows = []
    progress = st.progress(0, text="시세 조회 중...")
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
        progress.progress((i + 1) / len(bonds), text="시세 조회 중...")
    progress.empty()

    st.subheader(f"{company} · 만기 전 회사채 {len(rows)}건")
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)

    # 종목 선택 → 30일 추이 차트
    traded = [r for r in rows if r["최근가(원)"] != "거래 없음"]
    if traded:
        pick = st.selectbox("추이 차트 보기", traded, format_func=lambda r: r["종목명"])
        df = pd.DataFrame(get_prices(pick["ISIN"]))
        df["날짜"] = pd.to_datetime(df["basDt"], format="%Y%m%d")
        df["수익률"] = pd.to_numeric(df.get("clprBnfRt"), errors="coerce")
        df["가격"] = pd.to_numeric(df.get("clprPrc"), errors="coerce")
        tab1, tab2 = st.tabs(["수익률", "가격"])
        tab1.line_chart(df, x="날짜", y="수익률")
        tab2.line_chart(df, x="날짜", y="가격")
    else:
        st.info("최근 30일간 장내 거래된 종목이 없습니다.")

st.caption("※ 금융위원회 공공데이터(전 영업일 기준 장내 시세)를 사용하며, 정보 제공 목적입니다. "
           "국내 회사채는 장외 거래가 많아 '거래 없음'이 자주 표시될 수 있습니다.")
