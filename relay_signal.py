#!/usr/bin/env python3
# =====================================================================================
# Relay (QQQ 중심 4자산 배분) — 매일 아침 신호 계산 + 텔레그램 발송
#
# 2026-12-26까지의 전략 이름은 QQQ Ballast, 파일 이름은 ballast_signal.py였다.
# GitHub의 relay.yml이 이 파일 이름(relay_signal.py)으로 실행한다. 이름을 바꾸면 relay.yml도 함께 고친다.
#
# [지금 조건]  2026-12-26 결정. 나중에 바뀔 수 있다 → 아래 "1. 설정 구역"만 고치면 된다.
#   QQQ : 최대 70% (첫 매수 50% + 추가 20%)
#         매수  회복(종가 > 200일 최고 종가의 85%) 또는 공포(200일선 상승 중 + 최근 3일 안에 -DI 40 이상)
#         추가  종가가 산 가격보다 5% 이상 오르면
#         매도  산 뒤 최고 종가에서 -8%면 가진 것의 절반, -15%면 전량. 되사기 없음. 전량 매도 뒤 3거래일 쉼
#   TLT : 20일선이 110일선 위면 보유, 아래면 전량 매도
#   GLD : 40일선이 200일선 위면 보유, 아래면 전량 매도
#   XLE : 200일선이 20거래일 전보다 높으면 매수, 0.5% 넘게 낮아지면 전량 매도 (몫 전부 사용)
#   배분 : QQQ를 뺀 나머지를 TLT·GLD·XLE가 1/3씩. 꺼진 자산의 몫은 현금으로 둔다
#
# [배당]  신호에 쓰는 가격은 모두 '배당 제외'(액면분할만 반영한 가격, 토스 차트와 같음).
#         성과(CAGR·MDD·샤프·칼마)만 '배당 포함'으로 계산한다. 분배금도 계좌에 들어오는 돈이기 때문이다.
#
# [매매]  신호는 미국장 종가로 정하고, 다음 거래일에 사고판다(백테스트는 다음 거래일 시초가 체결로 가정).
#
# [실행]
#   python relay_signal.py                                실제 발송 (환경변수 필요)
#   python relay_signal.py --dry-run                      발송하지 않고 화면에만 출력
#   python relay_signal.py --dry-run --asof 2026-11-19    그 날짜 종가 기준 메시지 보기
#   python relay_signal.py --check                        지금 조건의 과거 성과 확인 (조건을 바꾼 뒤 꼭 실행)
#   야후 대신 저장한 파일을 쓰려면 뒤에  --source csv --csv-dir 폴더  를 붙인다
#
# 환경변수: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
#
# [변경 이력]
#   2026-12-26  전략 이름을 QQQ Ballast → Relay로, 파일 이름을 ballast_signal.py → relay_signal.py로 변경 (규칙과 숫자는 그대로)
#   2026-12-26  네 자산 규칙을 모두 새로 정함. 가격 기준을 배당 포함 → 배당 제외로 변경. 메시지 형식 개편
#   2026-11-25  (이전 로직) 메시지 하단 근거 블록 추가
# =====================================================================================
import argparse
import glob
import os
import sys
import time
import traceback
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

# #####################################################################################
# 1. 설정 구역 — 조건을 바꿀 때는 이 구역만 고친다
# #####################################################################################
# 바꾸는 순서
#   1) 아래 값을 바꾼다. '선택지'로 적힌 줄을 쓰려면 지금 줄 앞에 #을 붙이고, 선택지 줄의 #을 지운다.
#   2) --check 로 과거 성과를, --dry-run 으로 오늘 비중을 확인한다.
#      ※ 이 코드는 매일 과거부터 다시 계산하므로, 조건을 바꾸면 오늘 비중이 바로 달라질 수 있다.
#   3) Relay_종합요약.md 의 '변경 이력'에 날짜, 바꾼 값, 이유를 적는다.
#
# 선택지 옆 숫자 = 그 한 가지만 바꿨을 때의 계좌 전체 성과  CAGR / MDD / 샤프 / 칼마
#   (신호: 배당 제외, 수익: 배당 포함, 비용 0.1%, 현금이자 없음, 2005-02-25~2026-12-21)

STRATEGY_NAME = "Relay"              # 전략 이름. 메시지 제목에 표시된다
RULE_VERSION = "2026-12-26"          # 조건을 바꾼 날짜. 메시지 맨 아래에 표시된다

# ---- [가격 기준] --------------------------------------------------------------------
PRICE_BASIS = "plain"                # 확정: 배당 제외. 토스 차트와 같은 숫자      12.3 / -12.2 / 1.12 / 1.00
# PRICE_BASIS = "adjusted"           # 선택지: 배당 포함(조정 종가). 토스와 다름   13.3 / -12.4 / 1.18 / 1.07

# ---- [QQQ 비중] 첫 매수 + 추가 매수 = 최대 비중 ----------------------------------------
QQQ_FIRST, QQQ_ADD = 0.50, 0.20      # 확정: 최대 70%                              12.3 / -12.2 / 1.12 / 1.00
# QQQ_FIRST, QQQ_ADD = 0.40, 0.20    # 선택지: 최대 60%                            11.7 / -12.2 / 1.13 / 0.96
# QQQ_FIRST, QQQ_ADD = 0.50, 0.25    # 선택지: 최대 75%                            12.5 / -12.3 / 1.11 / 1.02
# QQQ_FIRST, QQQ_ADD = 0.50, 0.30    # 선택지: 최대 80%                            12.8 / -12.8 / 1.10 / 1.00

# ---- [QQQ 규칙] ---------------------------------------------------------------------
QQQ_RULE = dict(
    high_days=200,                   # 회복: 최고 종가를 찾는 기간(거래일)
    recover=0.85,                    # 회복: 종가가 그 최고 종가의 85%보다 높으면 매수
    fear_on=True,                    # 공포 매수 사용 여부. 끄려면 False (끄면 12.1 / -15.0 / 1.12 / 0.80)
    fear_di=40.0,                    # 공포: -DI가 이 값 이상이면 매수
    fear_days=3,                     # 공포: 최근 3거래일 안에 있었으면 인정 (쉬는 기간에 뜬 신호를 놓치지 않기 위해)
    di_period=14,                    # -DI 계산 기간 (토스 DMI 기본값 14와 같음)
    trend_ma=200, trend_back=20,     # 공포: 200일선이 20거래일 전보다 높을 때만 인정
    wait_days=3,                     # 전량 매도 뒤 쉬는 거래일 수
    add_gain=0.05,                   # 종가가 산 가격보다 5% 이상 오르면 추가 매수
    stop_half=0.08, half_frac=0.50,  # 산 뒤 최고 종가에서 -8%면 가진 것의 50%를 매도
    stop_all=0.15,                   # 산 뒤 최고 종가에서 -15%면 전량 매도
)

# ---- [위성 규칙] ---------------------------------------------------------------------
TLT_RULE = dict(fast=20, slow=110)   # 20일선 > 110일선이면 보유
GLD_RULE = dict(fast=40, slow=200)   # 40일선 > 200일선이면 보유
GLD_OVERHEAT = None                  # 확정: 과열 매도 쓰지 않음
# GLD_OVERHEAT = (0.25, 0.10)        # 선택지: 종가가 200일선보다 25% 넘게 높으면 전량 매도, 10% 안으로 식으면 다시 매수
                                     #         (12.6 / -12.2 / 1.16 / 1.03. 사례가 적어 채택하지 않음)
XLE_RULE = dict(ma=200, back=20, sell_margin=0.005)  # 200일선을 20거래일 전과 비교. 0.5% 넘게 낮아지면 매도

# ---- [배분] QQQ를 뺀 나머지를 나누는 몫. 합이 1을 넘으면 안 된다. 꺼진 자산의 몫은 현금 -------
SAT_SLOT = {"TLT": 1 / 3, "GLD": 1 / 3, "XLE": 1 / 3}     # 확정: 1/3씩             12.3 / -12.2 / 1.12 / 1.00
# SAT_SLOT = {"TLT": 1 / 3, "GLD": 1 / 3, "XLE": 1 / 6}   # 선택지: XLE만 절반       11.2 / -11.7 / 1.15 / 0.96

# ---- [메모] 메시지 맨 위에 보여 줄 한 줄. 적어 둔 날짜가 지나면 저절로 사라진다. 없애려면 NOTICE = "" -------
#      조건을 바꾸면 목표 비중도 바로 바뀌므로, 그때마다 안내 글과 날짜를 새로 적어 두면 좋다.
NOTICE = "새 규칙으로 바꾼 첫 주입니다. 보유 비중을 아래 목표 비중에 한 번 맞추세요 (맞췄으면 그대로)"
NOTICE_UNTIL = "2027-01-02"

# ---- [임박 표시] 표시만 바뀌고 매매에는 영향이 없다 ---------------------------------------
NEAR_LINE = 0.025                    # QQQ: 매도선·매수선까지 2.5% 이내면 임박
NEAR_DAYS = 3                        # TLT·GLD·XLE: 3거래일 안에 신호가 바뀔 수 있으면 임박
NEAR_MOVE = 0.01                     #   위 계산에서 가격이 지금보다 ±1% 움직인 경우까지 본다
LOOK_DAYS = 60                       # "지금 가격이 이어지면 며칠 뒤 바뀌나"를 앞으로 며칠까지 볼지

# ---- [데이터 점검] --------------------------------------------------------------------
JUMP_LIMIT = 0.30                    # 하루에 30% 넘게 변하면 액면분할이 덜 반영된 것으로 보고 신호를 멈춘다
                                     #   (참고: 2005년 이후 네 자산의 하루 최대 변동은 XLE -20.1%)
# #####################################################################################
# 설정 구역 끝. 아래는 계산과 발송 코드다. 보통은 고칠 필요가 없다.
# #####################################################################################

ASSETS = ["QQQ", "TLT", "GLD", "XLE"]
SATS = ["TLT", "GLD", "XLE"]
HIST_START = {"QQQ": "1999-03-10", "TLT": "2002-07-30", "GLD": "2004-11-18", "XLE": "1998-12-22"}  # 상장일부터 계산
MIN_BARS = 60                        # 상장 초기에는 최소 60거래일 평균으로 이동평균선을 시작한다
TEST_START = "2005-02-25"            # 성과 계산 시작일
TEST_COST = 0.001                    # 성과 계산 비용 (한 번 사고팔 때 0.1%)
PERIODS = [("~2015", "2005-01-01", "2015-12-31"), ("2016~21", "2016-01-01", "2021-12-31"),
           ("2022", "2022-01-01", "2022-12-31"), ("2023~", "2023-01-01", "2099-12-31"),
           ("전체", "2005-01-01", "2099-12-31")]
KST, ET = ZoneInfo("Asia/Seoul"), ZoneInfo("America/New_York")
COLS = ["Date", "Open", "High", "Low", "Close", "Adj"]
BASIS_TXT = "배당 제외" if PRICE_BASIS == "plain" else "배당 포함"


def check_config():
    """설정값이 말이 되는지 먼저 확인한다. 잘못 고쳤으면 계산하지 않고 멈춘다."""
    if PRICE_BASIS not in ("plain", "adjusted"):
        raise ValueError('PRICE_BASIS는 "plain" 또는 "adjusted"여야 합니다')
    if not (0 < QQQ_FIRST <= 1 and QQQ_ADD >= 0 and QQQ_FIRST + QQQ_ADD <= 1.0001):
        raise ValueError("QQQ 첫 매수 + 추가 매수는 0보다 크고 100%를 넘지 않아야 합니다")
    if set(SAT_SLOT) != set(SATS) or min(SAT_SLOT.values()) < 0 or sum(SAT_SLOT.values()) > 1.0001:
        raise ValueError("SAT_SLOT은 TLT·GLD·XLE 세 개이고 합이 1을 넘지 않아야 합니다")
    if not 0 < QQQ_RULE["stop_half"] < QQQ_RULE["stop_all"] < 1:
        raise ValueError("QQQ 절반 매도 폭은 전량 매도 폭보다 작아야 합니다")
    for r in (TLT_RULE, GLD_RULE):
        if r["fast"] >= r["slow"]:
            raise ValueError("이동평균선은 fast(짧은 선)가 slow(긴 선)보다 작아야 합니다")


# =====================================================================================
# 2. 가격 가져오기 — 항상 '배당 제외' 가격과 '배당 포함' 가격을 함께 받아 둔다
#    Open/High/Low/Close = 배당 제외(액면분할만 반영), Adj = 배당 포함 종가
# =====================================================================================
def _clean(df: pd.DataFrame) -> pd.DataFrame:
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    if "Date" not in df.columns:
        df = df.reset_index()
        df = df.rename(columns={df.columns[0]: "Date"})
    df = df.rename(columns={"Adj Close": "Adj"})
    df["Date"] = pd.to_datetime(df["Date"]).dt.tz_localize(None).dt.normalize()
    if "Adj" not in df.columns:
        df["Adj"] = np.nan
    df = df[COLS].dropna(subset=["Open", "High", "Low", "Close"])
    return df.drop_duplicates("Date", keep="last").sort_values("Date").reset_index(drop=True)


def load_from_csv(csv_dir: str) -> dict:
    """프로젝트에 올려 둔 파일(QQQ_1d_....csv)이나 qqq_us_d.csv 이름의 파일을 읽는다."""
    out = {}
    for a in ASSETS:
        files = glob.glob(os.path.join(csv_dir, f"*{a}_1d_*.csv")) + glob.glob(os.path.join(csv_dir, f"{a.lower()}_us_d.csv"))
        if not files:
            raise FileNotFoundError(f"{csv_dir} 폴더에 {a} 파일이 없습니다 (예: {a}_1d_시작일_끝일.csv)")
        cands = [_clean(pd.read_csv(f, encoding="utf-8-sig")) for f in files]
        out[a] = max(cands, key=lambda d: d["Date"].iloc[-1])
    return out


def _y_chart_api(ticker, end):
    """야후 차트 주소를 직접 부른다. quote.close는 배당 제외, adjclose는 배당 포함이다."""
    import requests
    p1, p2 = int(pd.Timestamp(HIST_START[ticker]).timestamp()), int(pd.Timestamp(end).timestamp())
    last = None
    for host in ("query1", "query2"):
        try:
            r = requests.get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{ticker}",
                             params={"period1": p1, "period2": p2, "interval": "1d", "events": "div,splits"},
                             headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            r.raise_for_status()
            res = r.json()["chart"]["result"][0]
            q = res["indicators"]["quote"][0]
            off = res["meta"].get("gmtoffset", -18000)
            return _clean(pd.DataFrame({
                "Date": pd.to_datetime(res["timestamp"], unit="s") + pd.to_timedelta(off, unit="s"),
                "Open": q["open"], "High": q["high"], "Low": q["low"], "Close": q["close"],
                "Adj": res["indicators"]["adjclose"][0]["adjclose"]}))
        except Exception as e:  # noqa: BLE001
            last = e
    raise RuntimeError(f"차트 주소 실패: {last}")


def _y_download(ticker, end):
    import yfinance as yf
    # auto_adjust=False 를 꼭 적어야 한다. 적지 않으면 yfinance가 배당 포함 가격을 준다.
    return _clean(yf.download(ticker, start=HIST_START[ticker], end=end, auto_adjust=False, progress=False))


def _y_history(ticker, end):
    import yfinance as yf
    return _clean(yf.Ticker(ticker).history(start=HIST_START[ticker], end=end, auto_adjust=False))


def us_holidays(y0: int, y1: int) -> set:
    """미국 증시 정기 휴장일. 국장일 같은 임시 휴장은 알 수 없다."""
    try:
        from pandas.tseries.holiday import (AbstractHolidayCalendar, GoodFriday, Holiday, USLaborDay, USMartinLutherKingJr,
                                            USMemorialDay, USPresidentsDay, USThanksgivingDay, nearest_workday, sunday_to_monday)

        class NYSE(AbstractHolidayCalendar):
            rules = [Holiday("New Year", month=1, day=1, observance=sunday_to_monday), USMartinLutherKingJr, USPresidentsDay,
                     GoodFriday, USMemorialDay, Holiday("Juneteenth", month=6, day=19, start_date="2022-06-01", observance=nearest_workday),
                     Holiday("Independence", month=7, day=4, observance=nearest_workday), USLaborDay, USThanksgivingDay,
                     Holiday("Christmas", month=12, day=25, observance=nearest_workday)]
        return {d.date() for d in NYSE().holidays(f"{y0}-01-01", f"{y1}-12-31")}
    except Exception as e:  # noqa: BLE001
        print(f"휴장일 계산 실패(무시): {e}", file=sys.stderr)
        return set()


def session_closed(now_et: datetime) -> bool:
    """미국 동부시간 16:20(마감 20분 뒤)부터 오늘 종가를 쓴다. 한국시간으로 겨울 06:20, 여름 05:20.
    ※ 예전 코드는 17:30으로 되어 있어, 겨울(11~3월)에 06:30~07:30 사이에 실행되면 그날 종가를 버리는 문제가 있었다."""
    return (now_et.hour, now_et.minute) >= (16, 20)


def expected_session(now_et: datetime) -> date:
    """지금쯤 종가가 나와 있어야 할 마지막 미국 거래일."""
    d = now_et.date() if session_closed(now_et) else now_et.date() - timedelta(days=1)
    hol = us_holidays(d.year - 1, d.year)
    while d.weekday() >= 5 or d in hol:
        d -= timedelta(days=1)
    return d


def _gap(x: pd.DataFrame, y: pd.DataFrame) -> float:
    """두 가격표의 최근 300일 종가 차이(가장 큰 값). 한쪽에 배당 포함 가격이 섞이면 크게 나온다."""
    both = pd.concat([x.set_index("Date")["Close"], y.set_index("Date")["Close"]], axis=1, join="inner").iloc[-300:]
    return float((both.iloc[:, 1] / both.iloc[:, 0] - 1).abs().max())


def is_plain(ticker: str, df: pd.DataFrame) -> bool:
    """배당 제외 가격이 맞는지 확인한다. 배당을 주는 자산은 1년 전 '배당 포함 종가'가 '배당 제외 종가'보다 낮아야 한다."""
    if ticker == "GLD":                                            # GLD는 배당이 없어 두 가격이 같다
        return True
    r = (df["Adj"] / df["Close"]).iloc[-260]
    return bool(r < 0.999)                                         # 배당 포함 종가가 없으면(빈 값) 거짓


def fetch_best(ticker: str, now_et: datetime):
    """야후에서 가격을 받는 방법 세 가지를 모두 써 보고, 서로 같은 값을 주는 쪽 중 가장 최신인 것을 고른다.
    돌려주는 값: (가격표, 경고 목록, 믿을 수 있는지)"""
    end = (now_et.date() + timedelta(days=2)).strftime("%Y-%m-%d")
    got, why = [], ""
    for name, fn in (("download", _y_download), ("history", _y_history), ("chart", _y_chart_api)):
        try:
            df = fn(ticker, end)
            if len(df) and df["Date"].iloc[-1].date() == now_et.date() and not session_closed(now_et):
                df = df.iloc[:-1].reset_index(drop=True)          # 장중에 받은 오늘 가격은 버린다
            if len(df) < 300:
                raise RuntimeError(f"데이터가 너무 짧음({len(df)}일)")
            if not is_plain(ticker, df):
                raise RuntimeError("배당 제외 가격인지 확인되지 않아 쓰지 않음")
            got.append((name, df))
            print(f"[{ticker}] {name}: {df['Date'].iloc[-1].date()} 종가 {df['Close'].iloc[-1]:.2f} (배당 제외)")
        except Exception as e:  # noqa: BLE001
            why = str(e)
            print(f"[{ticker}] {name} 실패: {e}", file=sys.stderr)
    if not got:
        raise RuntimeError(f"{ticker} 가격을 가져오지 못했습니다 ({why[:80]})")
    votes = [sum(_gap(g[1], h[1]) <= 0.005 for h in got) for g in got]                       # 나와 값이 같은 방법의 수(자신 포함)
    k = max(range(len(got)), key=lambda j: (votes[j], got[j][1]["Date"].iloc[-1], -j))       # 많이 일치 → 최신 → 적은 순서
    if len(got) == 1 or votes[k] == len(got):
        return got[k][1], [], True
    others = ", ".join(got[j][0] for j in range(len(got)) if _gap(got[k][1], got[j][1]) > 0.005)
    note = f"{ticker} 가격이 받는 방법마다 다름({others}). " + ("일치하는 쪽을 사용함" if votes[k] > 1 else "어느 쪽이 맞는지 모름")
    return got[k][1], [note], votes[k] > 1


def load_from_yahoo(max_rounds: int = 4):
    """네 자산을 받는다. 최신 종가가 아직 없거나 날짜가 서로 다르면 2분 간격으로 최대 3번 더 받아 본다.
    돌려주는 값: (가격표 모음, 경고 목록, 있어야 할 날짜, 보류 단계)"""
    data, warns, exp, ok = {}, [], None, True
    for rnd in range(max_rounds):
        if rnd:
            print(f"다시 받기 {rnd}: 필요한 날짜 {exp}")
            time.sleep(120)
        now_et, warns, ok = datetime.now(ET), [], True
        exp = expected_session(now_et)
        for a in ASSETS:
            data[a], w, good = fetch_best(a, now_et)
            warns, ok = warns + w, ok and good
        last = {a: data[a]["Date"].iloc[-1].date() for a in ASSETS}
        if len(set(last.values())) == 1 and min(last.values()) >= exp:
            break
    return data, warns, exp, 0 if ok else 2


# =====================================================================================
# 3. 데이터 점검
# =====================================================================================
def check_data(data: dict, expected=None):
    """(경고 목록, 보류 단계). 0 = 정상, 1 = 새 종가가 없음(매매 보류, 비중은 참고로 표시), 2 = 가격이 이상함(비중도 표시 안 함)"""
    warns, hold = [], 0
    last = {a: data[a]["Date"].iloc[-1].date() for a in ASSETS}
    if len(set(last.values())) > 1:
        warns.append("자산마다 마지막 날짜가 다름: " + ", ".join(f"{a} {d:%m/%d}" for a, d in last.items()))
        hold = 1
    elif expected and min(last.values()) < expected:
        warns.append(f"{expected:%m/%d} 종가가 아직 없음 (받은 것은 {min(last.values()):%m/%d}까지)")
        hold = 1
    for a in ASSETS:
        c = data[a]["Close"]
        jump = (c / c.shift(1) - 1).iloc[-300:]
        if jump.abs().max() > JUMP_LIMIT:                          # 액면분할이 과거 가격에 아직 반영되지 않은 경우
            i = jump.abs().idxmax()
            warns.append(f"{a} 가격이 {data[a]['Date'][i]:%m/%d} 하루에 {jump[i] * 100:+.0f}% 변함. 액면분할 확인 필요")
            hold = 2
    t = data["TLT"]                                                # TLT는 매달 배당을 주므로 1년 전 두 가격은 반드시 달라야 한다
    if len(t) > 260 and t["Adj"].notna().iloc[-260] and abs(t["Adj"].iloc[-260] / t["Close"].iloc[-260] - 1) < 0.005:
        warns.append("TLT에 배당 포함 가격이 들어온 것 같음. 토스 차트와 비교 필요")
        hold = 2
    return warns, hold


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    """신호용 가격(Open~Close)과 성과용 배당 포함 시초가(TR_Open)를 만든다."""
    d = df.copy()
    f = (d["Adj"] / d["Close"]).fillna(1.0)
    d["TR_Open"] = d["Open"] * f
    if PRICE_BASIS == "adjusted":
        for c in ("Open", "High", "Low", "Close"):
            d[c] = d[c] * f
    return d


# =====================================================================================
# 4. 신호 계산
# =====================================================================================
def sma(x, k: int) -> np.ndarray:
    return pd.Series(x).rolling(k, min_periods=min(k, MIN_BARS)).mean().values


def back(x: np.ndarray, k: int) -> np.ndarray:
    """k거래일 전의 값."""
    return np.r_[np.full(k, np.nan), x[:-k]]


def minus_di(d: pd.DataFrame, period: int) -> np.ndarray:
    """-DI (DMI 보조지표의 빨간 선)."""
    h, l, pc = d["High"], d["Low"], d["Close"].shift(1)
    up, down = h.diff(), -l.diff()
    dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0))
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    avg = lambda s: s.ewm(alpha=1 / period, adjust=False).mean()  # noqa: E731
    return (100 * avg(dm) / avg(tr)).values


def qqq_signal(d: pd.DataFrame) -> dict:
    """QQQ 비중과, 메시지에 보여 줄 하루하루의 상태를 함께 계산한다."""
    R = QQQ_RULE
    c, o, n = d["Close"].values, d["Open"].values, len(d)
    top = pd.Series(c).rolling(R["high_days"], min_periods=1).max().values
    ma = sma(c, R["trend_ma"])
    with np.errstate(invalid="ignore"):
        rising = np.nan_to_num(ma > back(ma, R["trend_back"])).astype(bool)
    mdi = minus_di(d, R["di_period"])
    mdi_max = pd.Series(mdi).rolling(R["fear_days"], min_periods=1).max().values
    recover = c > top * R["recover"]
    fear = rising & (mdi_max >= R["fear_di"]) if R["fear_on"] else np.zeros(n, bool)

    w, log = np.zeros(n), [None] * n                  # log = 하루하루의 매매 상태(메시지용)
    hold, wait = 0.0, 10 ** 6
    s = dict(buy=None, fill=np.nan, known=False, peak=np.nan, peak_i=0, why="", di=np.nan, half_i=None, add_i=None, out_i=None, out_dd=None)
    for t in range(1, n):
        ev = ""
        if hold > 0:
            if c[t] > s["peak"]:
                s["peak"], s["peak_i"] = c[t], t
            dd = c[t] / s["peak"] - 1
            if s["half_i"] is None and dd <= -R["stop_half"]:
                hold, s["half_i"], ev = hold * (1 - R["half_frac"]), t, "half"
            if dd <= -R["stop_all"]:
                hold, wait, ev = 0.0, 0, "all"
                s["out_i"], s["out_dd"] = t, dd
            elif s["add_i"] is None and QQQ_ADD > 0 and c[t] / s["fill"] - 1 >= R["add_gain"]:
                hold, s["add_i"], ev = hold + QQQ_ADD, t, "add"
        else:
            wait += 1
            if (recover[t] or fear[t]) and wait >= R["wait_days"]:
                # 산 가격 = 다음 거래일 시초가. 신호가 오늘 나왔으면 아직 모르므로 종가로 잡아 둔다
                known = t + 1 < n
                price = o[t + 1] if known else c[t]
                why = " + ".join(x for x, ok in (("회복", recover[t]), ("공포", fear[t])) if ok)
                hold, ev = QQQ_FIRST, "buy"
                s = dict(s, buy=t, fill=price, known=known, peak=price, peak_i=t + 1 if known else t, why=why, di=mdi_max[t],
                         half_i=None, add_i=None, out_i=None, out_dd=None)
        w[t] = hold
        log[t] = dict(s, ev=ev, wait=wait)
    return dict(w=w, log=log, top=top, ma=ma, ma0=back(ma, R["trend_back"]), rising=rising, mdi=mdi, mdi_max=mdi_max,
                recover=recover, fear=fear)


def cross_signal(d: pd.DataFrame, fast: int, slow: int, overheat=None) -> dict:
    """짧은 이동평균선이 긴 이동평균선 위에 있으면 켜짐. (TLT, GLD)"""
    c = d["Close"].values
    f, s = sma(c, fast), sma(c, slow)
    with np.errstate(invalid="ignore"):
        on = np.nan_to_num(f > s).astype(bool)
    if overheat:                                                   # 선택 기능: 200일선에서 너무 멀어지면 팔고, 식으면 다시 산다
        dist, hot = c / sma(c, 200) - 1, False
        for t in range(len(c)):
            hot = bool(on[t]) and (dist[t] >= overheat[1] if hot else dist[t] > overheat[0])
            on[t] = on[t] and not hot
    return dict(on=on, fast=f, slow=s)


def slope_signal(d: pd.DataFrame, ma: int, back_days: int, margin: float) -> dict:
    """이동평균선이 며칠 전의 자기 값보다 높으면 켜짐, margin 넘게 낮아지면 꺼짐. 그 사이면 어제 상태 유지. (XLE)"""
    m = sma(d["Close"].values, ma)
    m0, on, s = back(m, back_days), np.zeros(len(m), bool), False
    for t in range(len(m)):
        if m[t] == m[t] and m0[t] == m0[t]:
            if not s and m[t] > m0[t]:
                s = True
            elif s and m[t] < m0[t] * (1 - margin):
                s = False
        on[t] = s
    return dict(on=on, now=m, ref=m0)


def compute(data: dict) -> dict:
    """네 자산의 신호와, 네 자산이 모두 거래된 날의 목표 비중을 계산한다."""
    d = {a: prepare(data[a]) for a in ASSETS}
    sig = {"QQQ": qqq_signal(d["QQQ"]),
           "TLT": cross_signal(d["TLT"], **TLT_RULE),
           "GLD": cross_signal(d["GLD"], **GLD_RULE, overheat=GLD_OVERHEAT),
           "XLE": slope_signal(d["XLE"], XLE_RULE["ma"], XLE_RULE["back"], XLE_RULE["sell_margin"])}
    m = pd.DataFrame({"Date": d["QQQ"]["Date"], "QQQ": sig["QQQ"]["w"], "o_QQQ": d["QQQ"]["TR_Open"]})
    for a in SATS:
        m = m.merge(pd.DataFrame({"Date": d[a]["Date"], f"on_{a}": sig[a]["on"], f"o_{a}": d[a]["TR_Open"]}), on="Date")
    for a in SATS:
        m[a] = (1 - m["QQQ"]) * SAT_SLOT[a] * m[f"on_{a}"]
    m["CASH"] = 1 - m[ASSETS].sum(axis=1)
    return dict(d=d, sig=sig, m=m.reset_index(drop=True))


# =====================================================================================
# 5. "언제 바뀌나" — 앞으로 가격이 지금의 (1+chg)배에 머문다고 보고 신호가 바뀌는 날을 센다
# =====================================================================================
def _tail_mean(cs, e, k):
    return (cs[e] - cs[e - k]) / k


def flip_cross(close, on, fast, slow, chg):
    if len(close) < slow:
        return None
    x = np.r_[close[-slow:], np.full(LOOK_DAYS, close[-1] * (1 + chg))]
    cs = np.r_[0.0, np.cumsum(x)]
    for i in range(1, LOOK_DAYS + 1):
        if (_tail_mean(cs, slow + i, fast) > _tail_mean(cs, slow + i, slow)) != on:
            return i
    return None


def flip_slope(close, on, ma, back_days, margin, chg):
    k = ma + back_days
    if len(close) < k:
        return None
    x = np.r_[close[-k:], np.full(LOOK_DAYS, close[-1] * (1 + chg))]
    cs = np.r_[0.0, np.cumsum(x)]
    for i in range(1, LOOK_DAYS + 1):
        a, b = _tail_mean(cs, k + i, ma), _tail_mean(cs, k + i - back_days, ma)
        if (on and a < b * (1 - margin)) or (not on and a > b):
            return i
    return None


def flip_view(fn):
    """(지금 가격이 이어질 때, ±NEAR_MOVE 안에서 가장 빠를 때) 신호가 바뀌는 거래일 수."""
    flat = fn(0.0)
    cand = [x for x in (flat, fn(NEAR_MOVE), fn(-NEAR_MOVE)) if x is not None]
    return flat, (min(cand) if cand else None)


# =====================================================================================
# 6. 메시지 만들기
# =====================================================================================
WD = "월화수목금토일"
OK, NO, WARN = "✔", "✘", "⚠️ 임박"


def pc(x, nd=1):
    v = round(x * 100, nd)
    return f"{v:+.{nd}f}%" if v else f"{0:.{nd}f}%"


def wt(x):
    s = f"{x * 100:.1f}"
    return (s[:-2] if s.endswith(".0") else s) + "%"


def day(d, ref):
    """올해면 12/24, 아니면 2025-10-17"""
    return f"{d.month}/{d.day}" if d.year == ref.year else f"{d:%Y-%m-%d}"


def since(on: np.ndarray) -> int:
    """지금 상태(켜짐/꺼짐)가 시작된 날의 위치. 기록 첫날부터 같으면 0"""
    t = len(on) - 1
    while t > 0 and on[t - 1] == on[-1]:
        t -= 1
    return t


def explain_qqq(R, w_now):
    """QQQ의 규칙, 근거, 상태. (본문 줄, 임박 설명 목록)"""
    P, d, S = QQQ_RULE, R["d"]["QQQ"], R["sig"]["QQQ"]
    c, dt, i = d["Close"].values, d["Date"], len(d) - 1
    ref, s, L, near = dt[i], S["log"][i], [], []
    D = lambda k: day(dt[k], ref)  # noqa: E731
    half, full, add = f"-{P['stop_half'] * 100:g}%", f"-{P['stop_all'] * 100:g}%", f"+{P['add_gain'] * 100:g}%"
    if w_now > 0:
        L.append(f"규칙: 산 뒤 최고 종가에서 {half}면 절반, {full}면 전량 매도")
        why = f"{s['why']}(-DI {s['di']:.0f})" if "공포" in s["why"] else s["why"]
        if s["ev"] == "buy":
            L.append(f"근거: 오늘 {why} 신호 → {wt(QQQ_FIRST)} 매수")
            L.append("상태: 산 가격은 다음 거래일 시초가로 정해짐")
            return L, near
        gain, dd = c[i] / s["fill"] - 1, c[i] / s["peak"] - 1
        L.append(f"근거: {D(s['buy'])} {why} 신호로 매수")
        for k, txt_today, txt in sorted((k, a_, b_) for k, a_, b_ in (
                (s["add_i"], f"  오늘 산 가격보다 {pc(gain)} → 추가 매수", f"{add}로 추가 매수"),
                (s["half_i"], f"  오늘 최고 종가에서 {pc(dd)} → 절반 매도", f"{half}로 절반 매도")) if k is not None):
            L.append(txt_today if k == i else f"  {D(k)} {txt}")
        L.append(f"상태: 산 가격 {s['fill']:,.2f}({D(s['buy'] + 1)}) → 지금 {pc(gain)}")
        L.append(f"  최고 종가 {s['peak']:,.2f}({D(s['peak_i'])}{' 산 가격' if s['peak'] == s['fill'] else ''}) → 지금 {pc(dd)}")
        lines = [("전량 매도선", s["peak"] * (1 - P["stop_all"]))]
        if s["half_i"] is None:
            lines.insert(0, ("절반 매도선", s["peak"] * (1 - P["stop_half"])))
        for k, (nm, x) in enumerate(lines):
            room = 1 - x / c[i]
            L.append(f"  {nm} {x:,.2f} ({room * 100:.1f}% 남음)")
            if k == 0 and room <= NEAR_LINE:
                near.append(f"{nm}까지 {room * 100:.1f}%")
        if s["add_i"] is None and QQQ_ADD > 0:
            x = s["fill"] * (1 + P["add_gain"])
            L.append(f"  추가 매수선 {x:,.2f} ({(x / c[i] - 1) * 100:.1f}% 남음)")
            if x / c[i] - 1 <= NEAR_LINE:
                near.append(f"추가 매수선까지 {(x / c[i] - 1) * 100:.1f}%")
        return L, near
    base, rec = S["top"][i] * P["recover"], bool(S["recover"][i])
    L.append(f"규칙: 전량 매도 뒤 {P['wait_days']}거래일 쉬고, ①회복 또는 ②공포면 {wt(QQQ_FIRST)} 매수")
    if s["out_i"] is not None:
        L.append(f"근거: {'오늘' if s['out_i'] == i else D(s['out_i'])} 종가가 산 뒤 최고 종가에서 {pc(s['out_dd'])} → 전량 매도")
        L.append(f"상태: 쉬는 기간 {min(s['wait'], P['wait_days'])}/{P['wait_days']}거래일 {OK if s['wait'] >= P['wait_days'] else NO}")
    L.append(f"  ①회복 {OK if rec else NO} 종가 {c[i]:,.2f}, 기준 {base:,.2f}" + ("" if rec else f" ({(base / c[i] - 1) * 100:.1f}% 부족)"))
    L.append(f"    기준 = {P['high_days']}일 최고 종가 {S['top'][i]:,.2f}의 {P['recover'] * 100:g}%")
    if P["fear_on"]:
        L.append(f"  ②공포 {OK if S['fear'][i] else NO} {P['trend_ma']}일선 {'상승' if S['rising'][i] else '하락'}, "
                 f"최근 {P['fear_days']}일 -DI 최고 {S['mdi_max'][i]:.0f} (기준 {P['fear_di']:g})")
    if s["wait"] + 1 >= P["wait_days"]:                            # 다음 종가부터 매수 신호가 나올 수 있는 날만 임박을 본다
        di = S["mdi"][max(0, i - P["fear_days"] + 2): i + 1].max()   # 다음 날에도 '최근 3일' 안에 들어 있는 값
        if rec or base / c[i] - 1 <= NEAR_LINE:
            near.append("다음 종가에 회복 매수 가능")
        elif P["fear_on"] and S["rising"][i] and di >= P["fear_di"] - 3:
            near.append("다음 종가에 공포 매수 가능")
    return L, near


def explain_sat(a, R):
    """TLT·GLD·XLE 근거. (본문 줄, 임박 설명 목록)"""
    d, S = R["d"][a], R["sig"][a]
    c, dt, i = d["Close"].values, d["Date"], len(d) - 1
    ref, on, L = dt[i], bool(S["on"][i]), []
    if a == "XLE":
        P = XLE_RULE
        L.append(f"규칙: {P['ma']}일선이 {P['back']}거래일 전보다 높으면 매수, {P['sell_margin'] * 100:g}% 넘게 낮아지면 전량 매도")
        g1 = S["now"][i] / S["ref"][i] - 1
        L.append(f"근거: {P['ma']}일선 {S['now'][i]:,.2f}, {P['back']}거래일 전 {S['ref'][i]:,.2f} → {pc(g1, 2)}")
        view = flip_view(lambda g: flip_slope(c, on, P["ma"], P["back"], P["sell_margin"], g))
        cause = (f"{P['ma']}일선이 올라 매수", f"{P['ma']}일선이 꺾여 매도")
    else:
        P = TLT_RULE if a == "TLT" else GLD_RULE
        L.append(f"규칙: {P['fast']}일선이 {P['slow']}일선 위면 보유, 아래면 전량 매도")
        f, s = S["fast"], S["slow"]
        L.append(f"근거: {P['fast']}일선 {f[i]:,.2f} {'>' if f[i] > s[i] else '<'} {P['slow']}일선 {s[i]:,.2f} "
                 f"({pc(f[i] / s[i] - 1, 2)}, 전날 {pc(f[i - 1] / s[i - 1] - 1, 2)})")
        if a == "GLD" and GLD_OVERHEAT and f[i] > s[i] and not on:
            L.append(f"  과열로 매도한 상태. 200일선보다 {GLD_OVERHEAT[1] * 100:g}% 안으로 식으면 다시 매수")
        view = flip_view(lambda g: flip_cross(c, bool(f[i] > s[i]), P["fast"], P["slow"], g))
        cause = (f"{P['fast']}일선이 위로 올라와 매수", f"{P['fast']}일선이 아래로 내려가 매도")
    k = since(S["on"])
    if k == 0:
        L.append("상태: 기록 시작부터 꺼져 있음" if not on else "상태: 기록 시작부터 켜져 있음")
    elif k == i:
        L.append(f"상태: 오늘 신호가 바뀜. {cause[0] if on else cause[1]}")
    elif on:
        o = d["Open"].values[k + 1]
        L.append(f"상태: {day(dt[k], ref)} 신호로 매수, 산 가격 {o:,.2f} → 지금 {pc(c[i] / o - 1)}")
    else:
        L.append(f"상태: {day(dt[k], ref)} 신호로 매도한 뒤 꺼져 있음")
    flat, fast_ = view
    word = "꺼짐" if on else "켜짐"
    L.append(f"  지금 가격이 이어지면 {f'{flat}거래일 뒤 {word}' if flat else f'{LOOK_DAYS}거래일 안에는 그대로'}")
    near = [f"빠르면 {fast_}거래일 뒤 {word}"] if fast_ is not None and fast_ <= NEAR_DAYS else []
    return L, near


def when_to_trade(bar: date, today: date):
    """매매할 날. today=오늘 / later=다음 월요일 / repeat=지난 메시지에 이미 나온 신호"""
    first = bar + timedelta(days=1)
    while first.weekday() >= 5:
        first += timedelta(days=1)
    return "later" if today < first else "today" if today == first else "repeat"


def build_message(R: dict, now_kst: datetime, warns=(), hold=0) -> str:
    m, i = R["m"], len(R["m"]) - 1
    bar, now, prev = m["Date"][i], m.iloc[i], m.iloc[i - 1]
    changed = {a: abs(now[a] - prev[a]) > 1e-9 for a in ASSETS}
    detail, nears = {}, {}
    for a in ASSETS:
        detail[a], nears[a] = explain_qqq(R, now[a]) if a == "QQQ" else explain_sat(a, R)

    # ---- 위쪽: 한눈에 보는 요약 ----
    out = [f"📊 {STRATEGY_NAME} | {bar.month}/{bar.day}({WD[bar.weekday()]}) 미국 종가", ""]
    if NOTICE and RULE_VERSION <= f"{now_kst:%Y-%m-%d}" <= NOTICE_UNTIL:
        out += [f"📝 {NOTICE}", ""]
    out += [f"⛔ {x}" for x in warns]
    if hold:
        out += ["⛔ 오늘 매매는 보류하세요", "GitHub Actions에서 Run workflow로 다시 실행하면 새로 계산합니다", ""]
        if hold == 2:
            return "\n".join(out).rstrip()
    trades = sorted((a for a in ASSETS if changed[a]), key=lambda a: now[a] - prev[a])   # 매도 먼저
    mode = when_to_trade(bar.date(), now_kst.date())
    if hold:
        out.append(f"아래는 {bar.month}/{bar.day} 종가 기준 참고용")
    elif not trades:
        out.append("✅ 할 매매 없음")
    else:
        head = {"today": "🔔 오늘 할 매매 (오후 2시쯤)", "later": "🔔 월요일에 할 매매 (오후 2시쯤)",
                "repeat": "🔁 지난 메시지와 같은 매매 (이미 했으면 그대로)"}[mode]
        out.append(head)
        for k, a in enumerate(trades, 1):
            out.append(f"{k}) {a} {'매수' if now[a] > prev[a] else '매도'}  {wt(prev[a])} → {wt(now[a])}")
    if mode == "repeat" and not hold:
        out.append("ℹ️ 미국 휴장이라 새 종가가 없습니다")
    out += ["", "목표 비중"]
    out += [f"{'🟢' if now[a] > 0 else '⚪'} {a}  {wt(now[a])}" for a in ASSETS] + [f"💵 현금 {wt(now['CASH'])}"]
    out.append("")
    hot = [f"{a}: {x}" for a in ASSETS for x in nears[a]]
    out += ([WARN] + [f"· {x}" for x in hot]) if hot else ["임박한 신호 없음"]

    # ---- 아래쪽: 자산별 규칙, 근거, 임박 여부 ----
    out += ["", f"━━ 근거 (가격은 {BASIS_TXT}) ━━"]
    for a in ASSETS:
        d = R["d"][a]
        c, on = d["Close"].values, (now[a] > 0 if a == "QQQ" else bool(R["sig"][a]["on"][-1]))
        state = "🟢 켜짐" if on else "⚪ 꺼짐"
        if on and now[a] <= 0:
            state += "(남은 몫 없음)"
        out += ["", f"[{a}] {state} · {wt(now[a])}", f"종가 {c[-1]:,.2f} ({pc(c[-1] / c[-2] - 1)})"]
        out += detail[a]
        if a != "QQQ" and changed[a] and R["sig"][a]["on"][-1] == R["sig"][a]["on"][-2]:
            out.append("  비중 변화는 QQQ 비중이 바뀌었기 때문")
        out.append(f"임박: {'⚠️ ' + ', '.join(nears[a]) if nears[a] else '아님'}")
    slot = "1/3씩" if len(set(SAT_SLOT.values())) == 1 and abs(sum(SAT_SLOT.values()) - 1) < 1e-9 else \
        " / ".join(f"{a} {SAT_SLOT[a] * 100:.0f}%" for a in SATS)
    out += ["", f"배분: QQQ 최대 {wt(QQQ_FIRST + QQQ_ADD)}, 나머지를 TLT·GLD·XLE가 {slot}. 꺼진 몫은 현금",
            f"규칙 버전 {RULE_VERSION} (조건은 바뀔 수 있음)"]
    return "\n".join(out)


# =====================================================================================
# 7. 성과 확인 (--check)  신호 = PRICE_BASIS, 수익 = 배당 포함
# =====================================================================================
def stats(r: pd.Series):
    e = np.r_[1.0, np.cumprod(1 + r.values)]
    cagr = e[-1] ** (252 / len(r)) - 1
    mdd = (e / np.maximum.accumulate(e) - 1).min()
    return cagr, mdd, r.mean() / r.std() * 252 ** 0.5, cagr / -mdd if mdd < 0 else 0.0


def returns(m: pd.DataFrame, W: pd.DataFrame, cost=TEST_COST) -> pd.Series:
    """t일 종가 신호 → t+1일 시초가 매매 → t+2일 시초가까지의 수익. 매일 목표 비중으로 맞춘다."""
    r = np.zeros(len(m) - 2)
    for a in W:
        w, o = W[a].values.astype(float), m[f"o_{a}"].values
        r += w[:-2] * (o[2:] / o[1:-1] - 1) - cost * np.abs(np.diff(np.r_[0.0, w[:-2]]))
    return pd.Series(r, index=pd.DatetimeIndex(m["Date"][2:]))


def check_backtest(R: dict):
    m = R["m"][R["m"]["Date"] >= TEST_START].reset_index(drop=True)
    has_div = all(R["d"][a]["Adj"].notna().mean() > 0.99 for a in ASSETS)
    print(f"\n[성과 확인] {m['Date'].iloc[0].date()} ~ {m['Date'].iloc[-1].date()}, 규칙 버전 {RULE_VERSION}")
    print(f"신호 가격: {BASIS_TXT} | 수익: {'배당 포함' if has_div else '배당 제외(파일에 Adj Close가 없음)'} | 비용 {TEST_COST * 100:g}%, 현금이자 없음")
    rows = {"QQQ B&H": returns(m, pd.DataFrame({"QQQ": np.ones(len(m))}), 0.0), "지금 조건": returns(m, m[ASSETS])}
    print(f"{'구간':10s}" + "".join(f"{k:>34s}" for k in rows) + "\n" + " " * 12 + "   CAGR /  MDD  / 샤프 / 칼마  " * 2)
    for nm, a, b in PERIODS:
        print(f"{nm:10s}" + "".join("{:>14.1f} / {:5.1f} / {:4.2f} / {:4.2f}".format(s[0] * 100, s[1] * 100, s[2], s[3])
                                    for s in (stats(r[a:b]) for r in rows.values())))
    if RULE_VERSION == "2026-12-26":
        print("문서 기준값(전체, 2026-12-21까지): 12.3 / -12.2 / 1.12 / 1.00. 데이터를 받은 날에 따라 조금 다를 수 있음")
    print("\n[최근 비중 변화] (신호가 나온 날, %)")
    ch = m[(m[ASSETS].diff().abs() > 1e-9).any(axis=1)].tail(10)
    print((ch.set_index(ch["Date"].dt.strftime("%Y-%m-%d"))[ASSETS + ["CASH"]] * 100).round(1).to_string())


# =====================================================================================
# 8. 발송과 실행
# =====================================================================================
def send_telegram(text: str):
    import requests
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage"
    last = None
    for attempt in range(3):
        try:
            r = requests.post(url, data={"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text[:4000],
                                         "disable_web_page_preview": True}, timeout=20)
            if r.status_code == 200:
                return
            last = f"{r.status_code} {r.text}"
        except Exception as e:  # noqa: BLE001
            last = type(e).__name__                                # 오류 글에 토큰이 섞이지 않게 종류만 남긴다
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"텔레그램 발송 실패: {last}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", choices=["yahoo", "csv"], default="yahoo")
    ap.add_argument("--csv-dir", default=".")
    ap.add_argument("--dry-run", action="store_true", help="발송하지 않고 화면에만 출력")
    ap.add_argument("--check", action="store_true", help="지금 조건의 과거 성과 확인")
    ap.add_argument("--asof", default=None, help="이 날짜까지의 가격만 쓴다 (예: 2026-11-19)")
    ap.add_argument("--now-kst", default=None, help="메시지를 받는 시각을 정해 시험 (예: 2026-11-20T06:30)")
    ap.add_argument("--force", action="store_true", help="(예전 명령과의 호환용. 아무 영향 없음)")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8")                   # 윈도우 명령창에서 그림 문자 때문에 멈추지 않게
    except Exception:  # noqa: BLE001
        pass
    try:
        check_config()
        data, warns, exp, hold0 = (load_from_csv(args.csv_dir), [], None, 0) if args.source == "csv" else load_from_yahoo()
        if args.asof:
            data = {a: d[d["Date"] <= args.asof].reset_index(drop=True) for a, d in data.items()}
            exp = None
        w2, hold = check_data(data, exp)
        hold = max(hold, hold0)
        same = min(d["Date"].iloc[-1] for d in data.values())      # 날짜가 다르면 네 자산이 모두 있는 날까지만 쓴다
        data = {a: d[d["Date"] <= same].reset_index(drop=True) for a, d in data.items()}
        R = compute(data)
        if args.check:
            check_backtest(R)
            return
        bar = R["m"]["Date"].iloc[-1]
        if args.now_kst:
            now_kst = datetime.fromisoformat(args.now_kst).replace(tzinfo=KST)
        elif args.asof or args.source == "csv":
            now_kst = datetime(bar.year, bar.month, bar.day, 6, 30, tzinfo=KST) + timedelta(days=1)   # 다음 날 아침에 받는 메시지
        else:
            now_kst = datetime.now(KST)
        msg = build_message(R, now_kst, warns + w2, hold)
        if args.dry_run:
            print(msg)
        else:
            send_telegram(msg)
            print("발송 완료")
    except Exception as e:  # noqa: BLE001
        print(traceback.format_exc(), file=sys.stderr)
        if not args.dry_run and not args.check:
            try:
                send_telegram(f"❌ {STRATEGY_NAME} 실행 오류\n{type(e).__name__}: {e}\n오늘 매매는 보류하고 GitHub Actions 기록을 확인하세요")
            except Exception:  # noqa: BLE001
                pass
        sys.exit(1)


if __name__ == "__main__":
    main()
