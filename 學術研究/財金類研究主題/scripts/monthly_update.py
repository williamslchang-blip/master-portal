#!/usr/bin/env python3
"""
Monthly Automated Finance Journal Crawler & Concept Atlas Rebuilder
Five Top International Finance Journals:
  Top 3:  JF, JFE, RFS
  Core 2: JBF, JEF

Data Sources:
  - Crossref REST API (by official journal ISSN)
  - OpenAlex REST API (abstract enrichment)

Outputs (all inside 學術研究/財金類研究主題/):
  - 五大財金期刊論文總表_最新.xlsx  (growing canonical workbook)
  - index.html                      (interactive 6-tab concept atlas)
  - 圖1_2025-2026_五大財金期刊研究概念分配與跨領域結合網絡圖.png
  - 圖2_2025-2026_財金主研究領域×前沿概念×實證方法結合熱力矩陣.png
  - update_log.json                 (sync history & latest run summary)
"""

import argparse
import datetime
import json
import math
import re
import time
import urllib.parse
import urllib.request
from collections import Counter
from itertools import combinations
from pathlib import Path

import numpy as np
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch, Circle
from matplotlib.lines import Line2D
from matplotlib import font_manager

try:
    from zoneinfo import ZoneInfo
    TAIPEI_TZ = ZoneInfo('Asia/Taipei')
except Exception:
    TAIPEI_TZ = datetime.timezone(datetime.timedelta(hours=8))

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_DIR = SCRIPT_DIR.parent
PORTAL_DIR = PROJECT_DIR.parent.parent

BASELINE_XLSX = PROJECT_DIR / '2025-2026_五大財金期刊論文總表_1142篇.xlsx'
CANONICAL_XLSX = PROJECT_DIR / '五大財金期刊論文總表_最新.xlsx'
ATLAS_TEMPLATE_PATH = SCRIPT_DIR / 'atlas_template.html'
ROADMAP_PATH = SCRIPT_DIR / 'finance_roadmap.json'
CAPM_MAP_PATH = SCRIPT_DIR / 'capm_axis_map.json'
ATLAS_OUT_PATH = PROJECT_DIR / 'index.html'
FIG1_OUT_PATH = PROJECT_DIR / '圖1_2025-2026_五大財金期刊研究概念分配與跨領域結合網絡圖.png'
FIG2_OUT_PATH = PROJECT_DIR / '圖2_2025-2026_財金主研究領域×前沿概念×實證方法結合熱力矩陣.png'
UPDATE_LOG_PATH = PROJECT_DIR / 'update_log.json'
PORTAL_INDEX_PATH = PORTAL_DIR / 'index.html'

USER_AGENT = 'MasterPortalFinanceAtlas/1.0 (https://williamslchang-blip.github.io/master-portal/; mailto:research-bot@users.noreply.github.com)'

JOURNAL_SPECS = [
    {'code': 'JF',  'tier': 'Top 3',  'ex_rfs': True,  'issn': '0022-1082', 'name': 'The Journal of Finance'},
    {'code': 'JFE', 'tier': 'Top 3',  'ex_rfs': True,  'issn': '0304-405X', 'name': 'Journal of Financial Economics'},
    {'code': 'RFS', 'tier': 'Top 3',  'ex_rfs': False, 'issn': '0893-9454', 'name': 'The Review of Financial Studies'},
    {'code': 'JBF', 'tier': 'Core 2', 'ex_rfs': True,  'issn': '0378-4266', 'name': 'Journal of Banking & Finance'},
    {'code': 'JEF', 'tier': 'Core 2', 'ex_rfs': True,  'issn': '0927-5398', 'name': 'Journal of Empirical Finance'},
]
JOURNAL_ORDER = [j['code'] for j in JOURNAL_SPECS]
EX_RFS_SET = {j['code'] for j in JOURNAL_SPECS if j['ex_rfs']}
TOP3_SET = {j['code'] for j in JOURNAL_SPECS if j['tier'] == 'Top 3'}

NON_ARTICLE_TITLE_RE = re.compile(
    r'^(editorial\b|corrigendum\b|erratum\b|retraction\b|withdrawal\b|book review\b|'
    r'call for papers\b|preface\b|foreword\b|editorial board\b|list of reviewers\b|'
    r'acknowledg(e)?ment of reviewers|in memoriam\b|obituary\b|correction to\b|'
    r'table of contents\b|author index\b|subject index\b|guest editorial\b|'
    r'report of the editor|minutes of the annual|afa\s+\d{4}|announcement\b)',
    re.I
)

DOMAIN_META = {
    'Corporate Finance, Governance, M&A & Innovation': {
        'id': 'D01', 'short': '公司理財與治理', 'zh': '公司理財、治理、併購與創新', 'color': '#1d4ed8'
    },
    'Asset Pricing, Factor Models & Derivatives': {
        'id': 'D02', 'short': '資產定價與衍生品', 'zh': '資產定價、因子模型與衍生性商品', 'color': '#7c3aed'
    },
    'Banking, Credit Intermediation & Financial Stability': {
        'id': 'D03', 'short': '銀行與金融穩定', 'zh': '銀行業、信用中介與金融穩定', 'color': '#0284c7'
    },
    'Household Finance, Real Estate & Labor Finance': {
        'id': 'D04', 'short': '家庭房貸與勞動', 'zh': '家庭理財、不動產／房貸與勞動金融', 'color': '#ea580c'
    },
    'Macro-Finance, Monetary Policy & Fixed Income': {
        'id': 'D05', 'short': '總體與固定收益', 'zh': '總體金融、貨幣政策與固定收益／主權債', 'color': '#0d9488'
    },
    'Market Microstructure, Retail, Behavioral & Information': {
        'id': 'D06', 'short': '微結構與行為財務', 'zh': '市場微結構、散戶行為、行為財務與資訊', 'color': '#d97706'
    },
    'Institutional Investors, Funds & Private Markets': {
        'id': 'D07', 'short': '機構基金與私募', 'zh': '機構投資人、基金與私募市場', 'color': '#6366f1'
    },
    'Climate, ESG & Sustainable Finance': {
        'id': 'D08', 'short': '氣候金融與ESG', 'zh': '氣候金融、ESG 與永續金融', 'color': '#059669'
    },
    'FinTech, Crypto/DeFi & AI/Data Economy': {
        'id': 'D09', 'short': '金融科技與加密AI', 'zh': '金融科技、加密資產／DeFi 與 AI 數據經濟', 'color': '#db2777'
    },
    'Empirical Methods, Econometrics & ML Forecasting': {
        'id': 'D10', 'short': '實證計量與ML預測', 'zh': '實證計量方法與機器學習預測', 'color': '#0891b2'
    },
    'Academic Profession / Meta-Finance': {
        'id': 'D11', 'short': '學術生態／元財金', 'zh': '學術生態／元財金', 'color': '#64748b'
    },
}
DOMAIN_ZH_TO_ID = {v['zh']: v['id'] for v in DOMAIN_META.values()}

FRONTIER_META = {
    'Climate, ESG & Biodiversity': {
        'id': 'F01', 'short': '氣候・ESG・生物多樣性', 'mini': '氣候與ESG', 'color': '#059669'
    },
    'AI / LLM / ML & Textual Analysis': {
        'id': 'F02', 'short': 'AI・LLM・ML與文本分析', 'mini': 'AI/LLM/ML', 'color': '#1d4ed8'
    },
    'Retail Investors, Social Media & Subjective Beliefs': {
        'id': 'F03', 'short': '散戶・社群媒體與主觀信念', 'mini': '散戶與信念', 'color': '#d97706'
    },
    'Labor, Inequality, Gender & Household Welfare': {
        'id': 'F04', 'short': '勞動・不平等・性別與家庭福利', 'mini': '勞動與不平等', 'color': '#ea580c'
    },
    'Crypto, DeFi, Stablecoins & FinTech/Payments': {
        'id': 'F05', 'short': '加密資產・DeFi・穩定幣與支付', 'mini': '加密與DeFi', 'color': '#db2777'
    },
    'Private Markets & NBFI (PE/VC/Private Credit/Shadow Banks)': {
        'id': 'F06', 'short': '私募信貸・PE/VC與影子銀行', 'mini': '私募與NBFI', 'color': '#7c3aed'
    },
    'Geopolitics, Trade, Sanctions & Supply Chains': {
        'id': 'F07', 'short': '地緣政治・出口管制・制裁與供應鏈', 'mini': '地緣與供應鏈', 'color': '#0d9488'
    },
    'Banking Fragility, Deposit Runs & Monetary Tightening': {
        'id': 'F08', 'short': '銀行脆弱性・存款擠兌與緊縮', 'mini': '銀行擠兌脆弱', 'color': '#dc2626'
    },
}

METHOD_META = {
    'Causal Inference (DID / IV / RDD / Natural Exp.)': {'id': 'M01', 'short': '準實驗因果推論', 'color': '#1d4ed8'},
    'Structural / Equilibrium / Theoretical Model': {'id': 'M02', 'short': '結構/均衡理論', 'color': '#7c3aed'},
    'Granular / Admin / Credit Registry / Transaction Data': {'id': 'M03', 'short': '細顆粒行政/交易', 'color': '#0d9488'},
    'Machine Learning / Deep Learning': {'id': 'M04', 'short': '機器學習/深度學習', 'color': '#0284c7'},
    'LLM / NLP / Textual Analysis': {'id': 'M05', 'short': 'LLM/文本分析', 'color': '#db2777'},
    'Survey / Subjective Expectations Data': {'id': 'M06', 'short': '問卷/主觀預期', 'color': '#d97706'},
    'Experiments (Lab / Field / RCT)': {'id': 'M07', 'short': '實驗法/Field RCT', 'color': '#dc2626'},
}

DEFAULT_OVERLAP_PAIRS = {
    ('D08', 'F01'), ('D09', 'F05'), ('D09', 'F02'), ('D10', 'F02'),
    ('D06', 'F03'), ('D04', 'F04'), ('D07', 'F06'), ('D03', 'F08'),
}

# Automated classifiers for newly crawled articles (curated baseline rows are preserved verbatim!)
DOMAIN_RULES = [
    ('Climate, ESG & Sustainable Finance',
     re.compile(r'\b(climate change|climate risk|carbon|emissions?|esg|green bond|greenium|greenwashing|sustainable finance|biodiversity|decarbon\w*|net.?zero|fossil fuel)\b', re.I)),
    ('FinTech, Crypto/DeFi & AI/Data Economy',
     re.compile(r'\b(cryptocurrenc\w*|bitcoin|ethereum|blockchain|defi|decentralized exchange|stablecoin|fintech|cashless|buy now,? pay later|bnpl|generative ai|chatgpt|cbdc)\b', re.I)),
    ('Banking, Credit Intermediation & Financial Stability',
     re.compile(r'\b(bank lending|bank run|deposit run|deposit franchise|uninsured deposit|deposit insurance|commercial bank|credit supply|syndicated loan|bank capital|basel|stress test|bank failure|loan officer)\b', re.I)),
    ('Household Finance, Real Estate & Labor Finance',
     re.compile(r'\b(mortgage|housing|real estate|household|consumer credit|student loan|retirement|401\(k\)|personal bankruptc\w*|labor market|wage|gender gap|pay gap|homeowner)\b', re.I)),
    ('Macro-Finance, Monetary Policy & Fixed Income',
     re.compile(r'\b(monetary policy|federal reserve|central bank|inflation|treasury|sovereign|government bond|convenience yield|yield curve|exchange rate|corporate bond|public debt|fiscal policy|fomc)\b', re.I)),
    ('Institutional Investors, Funds & Private Markets',
     re.compile(r'\b(mutual fund|hedge fund|private equity|private credit|private debt|direct lend\w*|venture capital|pension fund|institutional investor|etfs?|shadow bank|nonbank|nbfi)\b', re.I)),
    ('Market Microstructure, Retail, Behavioral & Information',
     re.compile(r'\b(microstructure|order flow|pfof|bid-ask|retail investor|social media|twitter|sentiment|overconfidence|analyst forecast|informed trading|short selling|price discovery|behavioral|cognitive bias)\b', re.I)),
    ('Asset Pricing, Factor Models & Derivatives',
     re.compile(r'\b(asset pricing|capm|factor model|factor zoo|pricing kernel|stochastic discount factor|option|implied volatilit\w*|0dte|vix|risk premi\w*|cross-section of.*return|demand system|momentum|betas?)\b', re.I)),
    ('Empirical Methods, Econometrics & ML Forecasting',
     re.compile(r'\b(econometric|estimator|asymptotic|bootstrap|shrinkage|machine learning|deep learning|neural network|quantile|forecasting|value-at-risk|expected shortfall|garch|inference)\b', re.I)),
    ('Corporate Finance, Governance, M&A & Innovation',
     re.compile(r'\b(corporate governance|board of directors|ceo|executive compensation|merger|acquisition|ipo|capital structure|leverage|dividend|payout|bankruptc\w*|innovation|patent|insider trading)\b', re.I)),
]

FRONTIER_RULES = [
    ('Climate, ESG & Biodiversity',
     re.compile(r'\b(climate|carbon|emissions?|esg|green bond|greenium|greenwashing|sustainable finance|biodiversity|flood|wildfire|decarbon\w*|energy transition)\b', re.I)),
    ('AI / LLM / ML & Textual Analysis',
     re.compile(r'\b(artificial intelligence|generative ai|genai|chatgpt|large language models?|llms?|machine learning|deep learning|neural network|nlp|textual analysis|text mining|transformer)\b', re.I)),
    ('Retail Investors, Social Media & Subjective Beliefs',
     re.compile(r'\b(retail investor|individual investor|social media|twitter|reddit|subjective beliefs?|survey expectations?|sentiment|lottery|overconfidence)\b', re.I)),
    ('Labor, Inequality, Gender & Household Welfare',
     re.compile(r'\b(labor|labour|employee|worker|wage|pay gap|gender|female|inequalit\w*|wealth distribution|racial|discrimination|household welfare)\b', re.I)),
    ('Crypto, DeFi, Stablecoins & FinTech/Payments',
     re.compile(r'\b(cryptocurrenc\w*|bitcoin|ethereum|blockchain|defi|decentralized exchange|stablecoin|fintech|cashless|digital payment|bnpl|cbdc)\b', re.I)),
    ('Private Markets & NBFI (PE/VC/Private Credit/Shadow Banks)',
     re.compile(r'\b(private equity|private credit|private debt|direct lend\w*|shadow bank|nonbank|non-bank|nbfi|venture capital|leveraged buyout|bdc)\b', re.I)),
    ('Geopolitics, Trade, Sanctions & Supply Chains',
     re.compile(r'\b(geopolitic\w*|tariff|trade war|export control|sanctions?|supply chain|production network|trade policy)\b', re.I)),
    ('Banking Fragility, Deposit Runs & Monetary Tightening',
     re.compile(r'\b(bank run|deposit run|deposit franchise|uninsured deposit|svb|silicon valley bank|bank fragilit\w*|bank failure|monetary tightening.*bank)\b', re.I)),
]

METHOD_RULES = [
    ('Causal Inference (DID / IV / RDD / Natural Exp.)',
     re.compile(r'\b(difference-in-differences|\bdid\b|natural experiment|quasi-experiment|instrumental variable|regression discontinuity|\brdd\b|staggered)\b', re.I)),
    ('Structural / Equilibrium / Theoretical Model',
     re.compile(r'\b(structural model|structural estimation|general equilibrium|dynamic equilibrium|theoretical model|equilibrium model)\b', re.I)),
    ('Granular / Admin / Credit Registry / Transaction Data',
     re.compile(r'\b(administrative data|credit registr\w*|tax data|account-level|transaction-level|loan-level|granular data|daily deposit)\b', re.I)),
    ('Machine Learning / Deep Learning',
     re.compile(r'\b(machine learning|deep learning|neural network|random forest|decision tree|p-trees?|xgboost|lasso|shrinkage)\b', re.I)),
    ('LLM / NLP / Textual Analysis',
     re.compile(r'\b(large language models?|llms?|chatgpt|gpt-?4|natural language processing|\bnlp\b|textual analysis|text mining|transformer)\b', re.I)),
    ('Survey / Subjective Expectations Data',
     re.compile(r'\b(survey data|survey of|subjective expectations?|subjective beliefs?|household survey|cfo survey)\b', re.I)),
    ('Experiments (Lab / Field / RCT)',
     re.compile(r'\b(field experiment|lab experiment|experimental market|randomized controlled|\brct\b|incentivized experiment)\b', re.I)),
]

MICRO_CONCEPTS = [
    ('公司治理與高管激勵', 'Corporate Gov. & Execs', '公司與治理',
     r'\b(corporate governance|board of directors|board independence|shareholder activism|proxy\w*|ceo\w*|executive compensation|insider trading|managerial|executive turnover)\b'),
    ('企業併購・IPO與資本結構', 'M&A, IPO & Cap. Structure', '公司與治理',
     r'\b(mergers?|acquisitions?|m&a|takeovers?|capital structure|leverage|debt maturity|payouts?|dividends?|repurchases?|ipos?|going public)\b'),
    ('企業創新與無形資產', 'Innovation & Intangibles', '公司與治理',
     r'\b(innovations?|patents?|r&d|intangibles?|startups?|entrepreneurs?\w*|technological change|research and development)\b'),
    ('財務困境・破產與信貸條款', 'Distress, Bankruptcy & Cov.', '公司與治理',
     r'\b(bankruptc\w*|default risk|financial distress|chapter 11|insolvenc\w*|recovery rates?|debt restructuring|covenants?)\b'),
    ('資產定價：CAPM／Beta／因子', 'CAPM, Beta & Factors', '定價與衍生品',
     r'\b(capm|capital asset pricing|factor models?|factor zoo|pricing kernels?|stochastic discount factors?|sdfs?|risk premi\w*|security market line|cross-section of\b.{0,25}\breturns?|betas?|alphas?)\b'),
    ('選擇權・波動率與0DTE', 'Options, Vol & 0DTE', '定價與衍生品',
     r'\b(options?|implied volatilit\w*|0dte|vix|variance risk|skewness|tail risk|jump risk|derivatives?|hedging|garch)\b'),
    ('需求體系與資金流定價', 'Demand System & Flows', '定價與衍生品',
     r'\b(demand systems?|demand elasticit\w*|inelastic\w*|price impact|price pressure|fund flows?|capital flows?|flow-driven|rebalancing|index inclusion)\b'),
    ('投資組合・異象與報酬預測', 'Portfolios & Return Pred.', '定價與衍生品',
     r'\b(return predictabilit\w*|out-of-sample|sharpe ratios?|efficient frontier|portfolio choice|portfolio optimization|asset allocation|anomal\w*|momentum)\b'),
    ('銀行放貸與信用供給', 'Bank Lending & Credit', '銀行與中介',
     r'\b(bank lending|credit supply|loan pricing|corporate loans?|syndicated loans?|relationship lending|credit rationing|loan officers?|small business lending|bank credit)\b'),
    ('銀行監管・資本與擠兌脆弱性', 'Bank Reg., Capital & Runs', '銀行與中介',
     r'\b(bank runs?|deposit runs?|deposit franchise|uninsured deposits?|deposit insurance|svb|silicon valley bank|bank failures?|bank fragilit\w*|capital requirements?|basel|stress tests?|bank regulation|prudential|gsib|g-sib|asset cap|regulatory capital)\b'),
    ('私募信貸・PE/VC與影子銀行', 'Private Credit, PE & NBFI', '銀行與中介',
     r'\b(private equity|private credit|private debt|direct lend\w*|shadow banks?\w*|nonbanks?|non-banks?|nbfis?|venture capital|leveraged buyouts?|bdcs?)\b'),
    ('共同基金・ETF與機構投資', 'Funds, ETFs & Inst.', '銀行與中介',
     r'\b(mutual funds?|hedge funds?|etfs?|institutional investors?|pension funds?|asset managers?|active management|passive invest\w*|smart beta)\b'),
    ('貨幣政策與央行傳導', 'Monetary Policy & CB', '總體與債市',
     r'\b(monetary policy|federal reserve|central banks?|interest rates?|rate hikes?|monetary tightening|quantitative easing|fomc|policy shocks?)\b'),
    ('通膨風險與公債殖利率', 'Inflation & Treasuries', '總體與債市',
     r'\b(inflation\w*|treasur\w*|sovereigns?|government bonds?|convenience yields?|yield curves?|term structure|public debt|fiscal policy)\b'),
    ('公司債・CDS與交易商中介', 'Corp. Bonds, CDS & Dealers', '總體與債市',
     r'\b(corporate bonds?|bond markets?|credit markets?|credit default swaps?|cds|credit spreads?|bond spreads?|bond liquidit\w*|dealers?|financial intermediar\w*)\b'),
    ('地緣政治・貿易制裁與供應鏈', 'Geopolitics & Supply Chain', '總體與債市',
     r'\b(geopolitic\w*|tariffs?|trade wars?|export controls?|sanctions?|supply chains?|production networks?|exchange rates?|foreign reserves?|trade policy)\b'),
    ('房貸鎖定與不動產金融', 'Mortgages & Real Estate', '家庭與勞動',
     r'\b(mortgages?|housing|real estate|homeowners?|refinanc\w*|lock-in|house prices?|foreclosures?|property markets?)\b'),
    ('家庭理財・消費信貸與退休', 'Household & Cons. Credit', '家庭與勞動',
     r'\b(households?|consumer credit|credit cards?|student loans?|student debt|buy now,? pay later|bnpl|retirement|401\(k\)|financial literacy|personal bankruptc\w*)\b'),
    ('勞動市場・性別與不平等', 'Labor, Gender & Ineq.', '家庭與勞動',
     r'\b(labor markets?|labour|employees?|workers?|wages?|pay gaps?|gender|female|inequalit\w*|wealth distribution|racial|discrimination|hiring)\b'),
    ('散戶交易・社群媒體與情緒', 'Retail, Social & Sent.', '微結構與行為',
     r'\b(retail investors?|individual investors?|social media|twitter|reddit|stocktwits|investor sentiment|sentiment|investor attention|lotter\w*|overconfidence)\b'),
    ('主觀信念・預期與認知偏誤', 'Beliefs & Behavioral Bias', '微結構與行為',
     r'\b(subjective beliefs?|expectations?|surveys?|extrapolat\w*|behavioral|behavioural|cognitive|biases?|inattention|prospect theory|probability weighting|miscalibration|analyst forecasts?)\b'),
    ('市場微結構・訂單流與資訊', 'Microstructure & Info.', '微結構與行為',
     r'\b(microstructure|order flows?|pfof|bid-ask|market liquidit\w*|price discovery|informed trading|high-frequency|short selling|limit orders?|market makers?|information asymmetry)\b'),
    ('氣候實體災害・保險與碳定價', 'Climate Risk, Ins. & Carbon', '氣候與ESG',
     r'\b(climate change|climate risks?|carbon\w*|emissions?|floods?|wildfires?|natural disasters?|hurricanes?|climate insurance|decarbon\w*|net.?zero|fossil fuels?|energy transition)\b'),
    ('ESG投資・綠色債券與漂綠', 'ESG, Greenium & CSR', '氣候與ESG',
     r'\b(esg|green bonds?|greenium|sustainable finance|impact investing|socially responsible|greenwashing|biodiversity|stakeholder capitalism|blended finance|corporate social)\b'),
    ('生成式AI・LLM與文本分析', 'GenAI, LLM & Textual', '科技與方法',
     r'\b(artificial intelligence|ai|generative ai|genai|chatgpt|large language models?|llms?|gpt-?4|natural language|nlp|textual analysis|text-based|text mining|transformers?)\b'),
    ('機器學習・深度學習與高維預測', 'ML, Deep Learning & Shrink.', '科技與方法',
     r'\b(machine learning|deep learning|neural networks?|random forests?|decision trees?|p-trees?|lasso|shrinkage|high-dimensional|predictive models?)\b'),
    ('加密資產・DeFi與數位支付', 'Crypto, DeFi & Payments', '科技與方法',
     r'\b(cryptocurrenc\w*|bitcoin|ethereum|blockchains?|defi|decentralized exchanges?|stablecoins?|fintech|cashless|digital payments?|smart contracts?|cbdc)\b'),
    ('準實驗因果推論與微觀行政資料', 'Causal ID & Admin Data', '科技與方法',
     r'\b(difference-in-differences|did|natural experiments?|quasi-experiments?|instrumental variables?|regression discontinuity|rdd|randomized|field experiments?|administrative data|credit registr\w*)\b'),
]
MICRO_COMPILED = [(zh, en, cl, re.compile(pat, re.I)) for zh, en, cl, pat in MICRO_CONCEPTS]


def configure_cjk_font():
    available = {f.name for f in font_manager.fontManager.ttflist}
    preferred = [
        'Microsoft JhengHei', 'Noto Sans CJK TC', 'Noto Sans TC',
        'WenQuanYi Zen Hei', 'WenQuanYi Micro Hei', 'PingFang TC', 'SimHei', 'DejaVu Sans'
    ]
    chosen = [f for f in preferred if f in available] or ['DejaVu Sans']
    plt.rcParams['font.sans-serif'] = chosen + ['DejaVu Sans']
    plt.rcParams['axes.unicode_minus'] = False
    print(f"[Font] Using matplotlib font stack: {plt.rcParams['font.sans-serif'][:3]}")


def http_get_json(url, timeout=25, retries=3):
    req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT, 'Accept': 'application/json'})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode('utf-8', errors='replace'))
        except Exception as e:
            if attempt == retries - 1:
                print(f"  [WARN] GET failed ({url[:90]}...): {e}")
                return None
            time.sleep(1.5 * (attempt + 1))
    return None


def strip_jats(text):
    if not text:
        return ''
    s = re.sub(r'<[^>]+>', ' ', str(text))
    return re.sub(r'\s+', ' ', s).strip()


def reconstruct_openalex_abstract(inv_idx):
    if not isinstance(inv_idx, dict) or not inv_idx:
        return ''
    positions = {}
    for word, idxs in inv_idx.items():
        for i in idxs:
            positions[i] = word
    return ' '.join(positions[i] for i in sorted(positions.keys())).strip() if positions else ''


def extract_pub_date(item):
    for key in ('published-print', 'published-online', 'issued', 'created'):
        dp = item.get(key, {}).get('date-parts')
        if dp and dp[0]:
            parts = dp[0]
            y = int(parts[0])
            m = int(parts[1]) if len(parts) > 1 and parts[1] else 1
            d = int(parts[2]) if len(parts) > 2 and parts[2] else 1
            return y, f"{y:04d}-{m:02d}-{d:02d}"
    now = datetime.datetime.now(TAIPEI_TZ)
    return now.year, now.strftime('%Y-%m-%d')


def classify_new_article(title, abstract):
    blob = f"{title} ; {abstract}"
    scores = []
    for dom_en, pat in DOMAIN_RULES:
        sc = len(pat.findall(title)) * 2 + len(pat.findall(blob))
        if sc > 0:
            scores.append((sc, dom_en))
    scores.sort(reverse=True)
    best_dom = scores[0][1] if scores else 'Corporate Finance, Governance, M&A & Innovation'
    sec_dom_zh = DOMAIN_META[scores[1][1]]['zh'] if len(scores) >= 2 and scores[1][0] >= 2 else None
    f_tags = [name for name, pat in FRONTIER_RULES if pat.search(blob)]
    has_full_abs = len(abstract.strip()) >= 80 and not abstract.strip().startswith('(無摘要')
    m_tags = [name for name, pat in METHOD_RULES if pat.search(blob)] if has_full_abs else []
    return best_dom, DOMAIN_META[best_dom]['zh'], sec_dom_zh, '; '.join(f_tags) if f_tags else None, '; '.join(m_tags) if m_tags else None


def load_existing_rows():
    src = CANONICAL_XLSX if CANONICAL_XLSX.exists() else BASELINE_XLSX
    print(f"[Load] Reading existing workbook: {src.name}")
    wb = openpyxl.load_workbook(src, read_only=True, data_only=True)
    sheet_name = '全部論文' if '全部論文' in wb.sheetnames else [s for s in wb.sheetnames if s.startswith('全部論文')][0]
    ws = wb[sheet_name]
    rows = list(ws.iter_rows(values_only=True))
    headers = list(rows[0])
    records = [list(r) for r in rows[1:] if any(r)]
    wb.close()
    print(f"[Load] Loaded {len(records)} finance papers.")
    return headers, records


def fetch_new_papers(existing_dois, lookback_days=90):
    cutoff = (datetime.datetime.now(TAIPEI_TZ) - datetime.timedelta(days=lookback_days)).strftime('%Y-%m-%d')
    print(f"[Fetch] Querying Crossref since {cutoff} (lookback={lookback_days}d) across 5 finance journals...")
    new_rows = []
    added_by_journal = Counter()

    for js in JOURNAL_SPECS:
        jcode, issn = js['code'], js['issn']
        cursor = '*'
        fetched_j = 0
        pages = 0
        while pages < 6:
            pages += 1
            q = urllib.parse.urlencode({
                'filter': f'from-pub-date:{cutoff},type:journal-article',
                'rows': '100',
                'cursor': cursor,
                'select': 'DOI,title,author,published-print,published-online,issued,volume,issue,abstract',
            })
            payload = http_get_json(f'https://api.crossref.org/journals/{issn}/works?{q}')
            if not payload or 'message' not in payload:
                break
            msg = payload['message']
            items = msg.get('items', [])
            if not items:
                break

            for item in items:
                doi = str(item.get('DOI') or '').strip()
                if not doi or doi.lower() in existing_dois:
                    continue
                titles = item.get('title') or []
                title = strip_jats(titles[0]) if titles else ''
                if not title or len(title) < 10 or NON_ARTICLE_TITLE_RE.match(title):
                    continue
                yr, pub_date = extract_pub_date(item)
                if yr < 2025:
                    continue

                authors_list = []
                for a in (item.get('author') or []):
                    nm = ' '.join(x for x in [a.get('given', ''), a.get('family', '')] if x).strip() or str(a.get('name') or '').strip()
                    if nm:
                        authors_list.append(nm)
                authors = '; '.join(authors_list)
                abstract = strip_jats(item.get('abstract'))

                if not abstract:
                    oa = http_get_json(f'https://api.openalex.org/works/https://doi.org/{urllib.parse.quote(doi, safe="")}', timeout=15, retries=2)
                    if oa and oa.get('abstract_inverted_index'):
                        abstract = reconstruct_openalex_abstract(oa['abstract_inverted_index'])
                if not abstract:
                    abstract = '(無摘要)'

                dom_en, dom_zh, sec_dom_zh, ftags, mtags = classify_new_article(title, abstract)
                new_rows.append([
                    jcode, str(yr), pub_date, item.get('volume'), item.get('issue'),
                    title, authors, dom_zh, dom_en, sec_dom_zh, ftags, mtags, None, doi, abstract
                ])
                existing_dois.add(doi.lower())
                added_by_journal[jcode] += 1
                fetched_j += 1
                time.sleep(0.12)

            next_cursor = msg.get('next-cursor')
            if not next_cursor or next_cursor == cursor or len(items) < 100:
                break
            cursor = next_cursor

        print(f"  {jcode:4s} (ISSN {issn}): +{fetched_j} new articles")

    return new_rows, dict(added_by_journal)


def save_canonical_excel(headers, records, sync_history):
    wb = openpyxl.Workbook()
    ws_sum = wb.active
    ws_sum.title = '統計總覽'
    n_total = len(records)
    years = sorted({str(r[1]) for r in records if r[1]})
    yr_span = f"{years[0]}–{years[-1]}" if len(years) > 1 else years[0]
    full_abs_n = sum(1 for r in records if r[14] and len(str(r[14]).strip()) >= 80 and not str(r[14]).strip().startswith('(無摘要') and not str(r[14]).strip().startswith('No abstract'))

    ws_sum['A1'] = f"{yr_span} 國際五大財金期刊（JF, JFE, RFS, JBF, JEF）統計總覽（N = {n_total:,}）"
    ws_sum['A1'].font = Font(name='Microsoft JhengHei', size=13, bold=True, color='0F172A')
    ws_sum['A2'] = f"資料來源：Crossref + OpenAlex + IDEAS/RePEc（完整摘要 {full_abs_n:,} 篇；每月月底自動同步更新）"
    ws_sum['A2'].font = Font(name='Microsoft JhengHei', size=10, color='475569')

    ws_sum['A4'] = '一、十大主研究領域 × 五本期刊分布（動態公式連結「全部論文」）'
    ws_sum['A4'].font = Font(name='Microsoft JhengHei', size=11, bold=True)
    sum_hdr = ['主研究領域（中文）', 'Primary Domain (EN)', '總篇數', '全體佔比', 'Top 3', 'JF', 'JFE', 'RFS', 'JBF', 'JEF']
    for ci, h in enumerate(sum_hdr, 1):
        cell = ws_sum.cell(row=5, column=ci, value=h)
        cell.font = Font(name='Microsoft JhengHei', bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='0F172A')
        cell.alignment = Alignment(horizontal='center')

    last_row = n_total + 1
    dom_keys = list(DOMAIN_META.keys())
    tot_row = 6 + len(dom_keys)
    for idx, dom_en in enumerate(dom_keys):
        rnum = 6 + idx
        ws_sum.cell(rnum, 1, DOMAIN_META[dom_en]['zh'])
        ws_sum.cell(rnum, 2, dom_en)
        ws_sum.cell(rnum, 3, f'=COUNTIF(全部論文!$I$2:$I${last_row}, B{rnum})')
        c_pct = ws_sum.cell(rnum, 4, f'=C{rnum}/$C${tot_row}')
        c_pct.number_format = '0.0%'
        ws_sum.cell(rnum, 5, f'=SUM(F{rnum}:H{rnum})')
        for ji, jcode in enumerate(JOURNAL_ORDER):
            ws_sum.cell(rnum, 6 + ji, f'=COUNTIFS(全部論文!$I$2:$I${last_row}, B{rnum}, 全部論文!$A$2:$A${last_row}, "{jcode}")')

    ws_sum.cell(tot_row, 1, '總計').font = Font(bold=True)
    ws_sum.cell(tot_row, 3, f'=SUM(C6:C{tot_row-1})').font = Font(bold=True)
    ws_sum.cell(tot_row, 4, f'=SUM(D6:D{tot_row-1})').number_format = '0.0%'
    for col_i in range(5, 11):
        col_let = openpyxl.utils.get_column_letter(col_i)
        ws_sum.cell(tot_row, col_i, f'=SUM({col_let}6:{col_let}{tot_row-1})').font = Font(bold=True)

    ws_all = wb.create_sheet('全部論文')
    ws_all.append(headers)
    for ci in range(1, len(headers) + 1):
        c = ws_all.cell(1, ci)
        c.font = Font(name='Microsoft JhengHei', bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor='1E293B')
    for r in records:
        ws_all.append(r)

    ws_capm = wb.create_sheet('CAPM與資產定價核心')
    ws_capm.append(headers)
    for r in records:
        if r[12] == '是':
            ws_capm.append(r)

    ws_log = wb.create_sheet('每月自動同步紀錄')
    ws_log.append(['同步時間 (UTC+8)', '新增總數', '累計總篇數', '各期刊新增明細', '執行模式'])
    for item in sync_history:
        ws_log.append([
            item.get('timestamp', ''),
            item.get('added_total', 0),
            item.get('total_papers', 0),
            json.dumps(item.get('added_by_journal', {}), ensure_ascii=False),
            item.get('mode', 'scheduled'),
        ])

    wb.save(CANONICAL_XLSX)
    print(f"[Excel] Saved {CANONICAL_XLSX.name} ({n_total:,} papers)")


def compute_mds_coords(vecs):
    X = np.array(vecs, dtype=float)
    norms = np.linalg.norm(X, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    Xn = X / norms
    sim = np.clip(Xn @ Xn.T, -1.0, 1.0)
    D = np.sqrt(np.maximum(0.0, 1.0 - sim))
    n = X.shape[0]
    H = np.eye(n) - np.ones((n, n)) / n
    B = -0.5 * H @ (D ** 2) @ H
    eigvals, eigvecs = np.linalg.eigh(B)
    idx_sort = np.argsort(eigvals)[::-1]
    ev = eigvals[idx_sort]
    evec = eigvecs[:, idx_sort]
    pos_eigs = np.maximum(ev, 0.0)
    neg_count = int(np.sum(ev < -1e-9))
    total_pos = float(np.sum(pos_eigs)) or 1.0
    var_ratios = [round(float(pos_eigs[0] / total_pos * 100), 1), round(float(pos_eigs[1] / total_pos * 100), 1)]
    top2 = np.maximum(ev[:2], 1e-6)
    raw_coords = evec[:, :2] * np.sqrt(top2)

    orig_d, proj_d = [], []
    for i in range(n):
        for j in range(i + 1, n):
            orig_d.append(D[i, j])
            proj_d.append(math.hypot(raw_coords[i, 0] - raw_coords[j, 0], raw_coords[i, 1] - raw_coords[j, 1]))
    rx = np.argsort(np.argsort(orig_d)).astype(float)
    ry = np.argsort(np.argsort(proj_d)).astype(float)
    shepard_rho = round(float(np.corrcoef(rx, ry)[0, 1]), 3)

    max_abs = float(np.max(np.abs(raw_coords))) or 1.0
    coords = raw_coords / max_abs
    return coords, var_ratios, shepard_rho, neg_count


def build_analytics_payload(records, capm_axis_map, sync_meta):
    N = len(records)
    years_all = sorted({int(str(r[1])) for r in records if r[1] and str(r[1]).isdigit()})

    dom_c = Counter()
    dom_25_5, dom_26_5, dom_25_4, dom_26_4 = Counter(), Counter(), Counter(), Counter()
    front_c = Counter()
    front_25_5, front_26_5, front_25_4, front_26_4 = Counter(), Counter(), Counter(), Counter()
    meth_c = Counter()
    dom_front, front_front, dom_method, front_method = Counter(), Counter(), Counter(), Counter()
    micro_c, micro_cooc = Counter(), Counter()
    micro_25_5, micro_26_5, micro_25_4, micro_26_4 = Counter(), Counter(), Counter(), Counter()

    y25_5 = y26_5 = y25_4 = y26_4 = 0
    full_abs_count = with_method_count = cross_domain_papers = capm_core_count = 0
    multi_frontier_hist = Counter()

    mc_zh_to_id = {zh: f'MC{i+1:02d}' for i, (zh, _, _, _) in enumerate(MICRO_CONCEPTS)}
    papers_slim = []

    for r in records:
        j, yr, dt, vol, iss, title, auth, dom_zh, dom_en, sec_dom_zh, ftags, mtags, capm_flag, doi, abst = r
        if dom_en not in DOMAIN_META:
            dom_en = 'Academic Profession / Meta-Finance'
        did = DOMAIN_META[dom_en]['id']
        sd_id = DOMAIN_ZH_TO_ID.get(str(sec_dom_zh or '').strip(), '')
        yr_i = int(str(yr)) if yr and str(yr).isdigit() else 2026
        in_ex_rfs = j in EX_RFS_SET

        if yr_i == 2025:
            y25_5 += 1
            if in_ex_rfs: y25_4 += 1
        elif yr_i == 2026:
            y26_5 += 1
            if in_ex_rfs: y26_4 += 1

        f_list = [t.strip() for t in str(ftags).split(';') if t.strip() in FRONTIER_META] if ftags else []
        m_list = [t.strip() for t in str(mtags).split(';') if t.strip() in METHOD_META] if mtags else []
        f_ids = [FRONTIER_META[x]['id'] for x in f_list]
        m_ids = [METHOD_META[x]['id'] for x in m_list]

        abst_raw = str(abst or '').strip()
        has_full_abs = (len(abst_raw) >= 80) and (not abst_raw.startswith('(無摘要')) and (not abst_raw.startswith('No abstract'))
        if has_full_abs: full_abs_count += 1
        if m_ids: with_method_count += 1

        doi_s = str(doi or '').strip()
        capm_axis = capm_axis_map.get(doi_s.lower(), '')
        if capm_axis: capm_core_count += 1

        dom_c[dom_en] += 1
        if yr_i == 2025:
            dom_25_5[dom_en] += 1
            if in_ex_rfs: dom_25_4[dom_en] += 1
        elif yr_i == 2026:
            dom_26_5[dom_en] += 1
            if in_ex_rfs: dom_26_4[dom_en] += 1

        multi_frontier_hist[len(f_ids)] += 1
        if any((did, fid) not in DEFAULT_OVERLAP_PAIRS for fid in f_ids):
            cross_domain_papers += 1

        for f in f_list:
            front_c[f] += 1
            dom_front[(dom_en, f)] += 1
            if yr_i == 2025:
                front_25_5[f] += 1
                if in_ex_rfs: front_25_4[f] += 1
            elif yr_i == 2026:
                front_26_5[f] += 1
                if in_ex_rfs: front_26_4[f] += 1
        for a, b in combinations(sorted(set(f_list)), 2):
            front_front[(a, b)] += 1

        for m in m_list:
            meth_c[m] += 1
            dom_method[(dom_en, m)] += 1
            for f in f_list:
                front_method[(f, m)] += 1

        abst_clean = abst_raw if has_full_abs else ''
        text_blob = f"{title or ''} ; {abst_clean}"
        mc_hits = []
        for zh, en, cl, pat in MICRO_COMPILED:
            if pat.search(text_blob):
                mc_hits.append(zh)
                micro_c[zh] += 1
                if yr_i == 2025:
                    micro_25_5[zh] += 1
                    if in_ex_rfs: micro_25_4[zh] += 1
                elif yr_i == 2026:
                    micro_26_5[zh] += 1
                    if in_ex_rfs: micro_26_4[zh] += 1
        for a, b in combinations(sorted(set(mc_hits)), 2):
            micro_cooc[(a, b)] += 1

        papers_slim.append({
            'j': j, 't': 1 if j in TOP3_SET else 2, 'y': yr_i,
            'ti': str(title or '').strip(), 'au': str(auth or '').strip(),
            'd': did, 'sd': sd_id, 'f': f_ids, 'm': m_ids,
            'abs': 1 if has_full_abs else 0,
            'mc': [mc_zh_to_id[x] for x in mc_hits],
            'ca': capm_axis, 'doi': doi_s,
        })

    mc_names = [x[0] for x in MICRO_CONCEPTS]
    mc_n = len(mc_names)
    mc_mat = np.zeros((mc_n, mc_n))
    for i, a in enumerate(mc_names):
        mc_mat[i, i] = 1.0
        for j, b in enumerate(mc_names):
            if i == j: continue
            c = micro_cooc.get((min(a, b), max(a, b)), 0)
            mc_mat[i, j] = c / math.sqrt((micro_c[a] or 1) * (micro_c[b] or 1))
    mc_coords, mc_var, shep_rho, neg_eigs = compute_mds_coords(mc_mat)

    def calc_delta(c25, c26, n25, n26):
        val = round((c26 / (n26 or 1) - c25 / (n25 or 1)) * 100.0, 1)
        return 0.0 if abs(val) < 0.05 else val

    front_list = list(FRONTIER_META.keys())
    meth_list = list(METHOD_META.keys())

    ff_links = []
    for i, a in enumerate(front_list):
        for j, b in enumerate(front_list):
            if j <= i: continue
            c = front_front.get((min(a, b), max(a, b)), 0)
            exp = front_c[a] * front_c[b] / N
            ff_links.append({
                's': FRONTIER_META[a]['id'], 't': FRONTIER_META[b]['id'],
                'c': c, 'lift': round(c / exp, 2) if exp > 0 else 0, 'exp': round(exp, 2)
            })

    df_matrix = []
    for dom_en in DOMAIN_META.keys():
        did = DOMAIN_META[dom_en]['id']
        for f in front_list:
            fid = FRONTIER_META[f]['id']
            c = dom_front[(dom_en, f)]
            df_matrix.append({
                'd': did, 'f': fid, 'c': c,
                'pct_d': round(c / dom_c[dom_en] * 100, 1) if dom_c[dom_en] else 0,
                'overlap': ((did, fid) in DEFAULT_OVERLAP_PAIRS)
            })

    summary = {
        'N': N, 'years': years_all,
        'y25_5': y25_5, 'y26_5': y26_5, 'y25_4': y25_4, 'y26_4': y26_4,
        'full_abs': full_abs_count, 'with_method': with_method_count,
        'method_mentions': sum(meth_c.values()),
        'with_frontier': N - multi_frontier_hist[0],
        'multi_frontier': N - multi_frontier_hist[0] - multi_frontier_hist[1],
        'cross_domain': cross_domain_papers,
        'cross_domain_pct': round(cross_domain_papers / N * 100, 1),
        'capm_core': capm_core_count,
        'multi_hist': {str(k): v for k, v in sorted(multi_frontier_hist.items())},
        'mds_var': mc_var, 'mds_shepard': shep_rho, 'mds_neg_eigs': neg_eigs,
        'sync': sync_meta,
    }

    meta = {
        'summary': summary,
        'journals': [
            {
                'id': js['code'], 'tier': js['tier'], 'ex_rfs': js['ex_rfs'], 'name': js['name'],
                'total': sum(1 for p in papers_slim if p['j'] == js['code']),
            } for js in JOURNAL_SPECS
        ],
        'domains': [
            {
                'id': DOMAIN_META[d]['id'], 'en': d, 'zh': DOMAIN_META[d]['zh'],
                'short': DOMAIN_META[d]['short'], 'color': DOMAIN_META[d]['color'],
                'total': dom_c[d], 'pct': round(dom_c[d] / N * 100, 1),
                'y25_5': dom_25_5[d], 'y26_5': dom_26_5[d], 'y25_4': dom_25_4[d], 'y26_4': dom_26_4[d],
                'd5_delta': calc_delta(dom_25_5[d], dom_26_5[d], y25_5, y26_5),
                'd4_delta': calc_delta(dom_25_4[d], dom_26_4[d], y25_4, y26_4),
            } for d in DOMAIN_META.keys()
        ],
        'frontiers': [
            {
                'id': FRONTIER_META[f]['id'], 'en': f, 'short': FRONTIER_META[f]['short'],
                'mini': FRONTIER_META[f]['mini'], 'color': FRONTIER_META[f]['color'],
                'total': front_c[f], 'pct': round(front_c[f] / N * 100, 1),
                'y25_5': front_25_5[f], 'y26_5': front_26_5[f], 'y25_4': front_25_4[f], 'y26_4': front_26_4[f],
                'd5_delta': calc_delta(front_25_5[f], front_26_5[f], y25_5, y26_5),
                'd4_delta': calc_delta(front_25_4[f], front_26_4[f], y25_4, y26_4),
            } for f in front_list
        ],
        'methods': [
            {
                'id': METHOD_META[m]['id'], 'en': m, 'short': METHOD_META[m]['short'],
                'color': METHOD_META[m]['color'], 'total': meth_c[m],
            } for m in meth_list
        ],
        'micro_concepts': [
            {
                'id': f'MC{i+1:02d}', 'zh': zh, 'en': en, 'cluster': cl,
                'total': micro_c[zh], 'pct': round(micro_c[zh] / N * 100, 1),
                'd5_delta': calc_delta(micro_25_5[zh], micro_26_5[zh], y25_5, y26_5),
                'd4_delta': calc_delta(micro_25_4[zh], micro_26_4[zh], y25_4, y26_4),
                'x': round(float(mc_coords[i, 0]), 4), 'y': round(float(mc_coords[i, 1]), 4),
            } for i, (zh, en, cl, _) in enumerate(MICRO_CONCEPTS)
        ],
        'ff_links': ff_links,
        'df_matrix': df_matrix,
        'dm_matrix': [
            {'d': DOMAIN_META[d]['id'], 'm': METHOD_META[m]['id'], 'c': dom_method[(d, m)]}
            for d in DOMAIN_META.keys() for m in meth_list
        ],
        'micro_links': [
            {'s': mc_zh_to_id[a], 't': mc_zh_to_id[b], 'c': c}
            for (a, b), c in micro_cooc.items() if c >= 8
        ],
    }
    return meta, papers_slim


def render_static_pngs(meta):
    configure_cjk_font()
    summary = meta['summary']
    N = summary['N']
    yr_span = f"{summary['years'][0]}–{summary['years'][-1]}"
    domains = [d for d in meta['domains'] if d['id'] != 'D11']
    frontiers = meta['frontiers']
    methods = meta['methods']
    ff_links = meta['ff_links']
    df_matrix = meta['df_matrix']
    dm_matrix = meta['dm_matrix']
    micros = meta['micro_concepts']
    micro_links = meta['micro_links']

    dom_by_id = {d['id']: d for d in meta['domains']}
    front_by_id = {f['id']: f for f in frontiers}

    # --- FIGURE 1 ---
    fig = plt.figure(figsize=(21, 12.5), dpi=220, facecolor='#f8fafc')
    fig.text(0.025, 0.962, f"{yr_span} 國際五大財金頂刊（N = {N:,}）學術研究概念分配與跨領域結合圖譜",
             fontsize=20, fontweight='bold', color='#0f172a')
    fig.text(0.025, 0.934,
             f"Top 3（JF・JFE・RFS）＋主力雙刊（JBF・JEF）｜完整摘要 {summary['full_abs']:,} 篇（{summary['full_abs']/N*100:.1f}%）｜前沿標籤 {summary['with_frontier']/N*100:.1f}%、非預設重疊跨主題 {summary['cross_domain_pct']}%、CAPM 核心 {summary['capm_core']} 篇｜更新：{summary['sync']['last_updated_date']}",
             fontsize=10.4, color='#475569')

    ax1 = fig.add_axes([0.02, 0.045, 0.54, 0.86], facecolor='#ffffff')
    ax1.set_xlim(-1.42, 1.42); ax1.set_ylim(-1.42, 1.42); ax1.axis('off')
    ax1.add_patch(FancyBboxPatch((-1.40, -1.40), 2.80, 2.80, boxstyle='round,pad=0.02,rounding_size=0.05',
                                 facecolor='#ffffff', edgecolor='#e2e8f0', linewidth=1.4, zorder=0))
    ax1.text(-1.33, 1.305, 'A. 核心概念分配與跨主題結合網絡（內環：八大前沿概念共現 ｜ 外環：十大主領域跨主題連結）',
             fontsize=12.0, fontweight='bold', color='#0f172a', zorder=10)
    ax1.text(-1.33, 1.225, '節點面積＝論文篇數 ｜ 內環實線＝前沿共現 3 篇以上（依篇數繪寬） ｜ 外環虛線＝主領域向非預設重疊前沿連結（5 篇以上）',
             fontsize=8.9, color='#64748b', zorder=10)

    cy, R_IN, R_OUT = -0.02, 0.50, 0.96
    ax1.add_patch(Circle((0, cy), R_IN, fill=False, edgecolor='#e2e8f0', linestyle='--', linewidth=1.0, zorder=1))
    ax1.add_patch(Circle((0, cy), R_OUT, fill=False, edgecolor='#f1f5f9', linestyle='-', linewidth=1.6, zorder=1))

    f_order = ['F01', 'F07', 'F04', 'F08', 'F06', 'F05', 'F02', 'F03']
    d_order = ['D08', 'D05', 'D04', 'D03', 'D07', 'D09', 'D10', 'D02', 'D06', 'D01']
    f_pos = {fid: (R_IN * math.cos(math.radians(112.5 - i * 45)), cy + R_IN * math.sin(math.radians(112.5 - i * 45))) for i, fid in enumerate(f_order)}
    d_pos = {did: (R_OUT * math.cos(math.radians(108 - i * 36)), cy + R_OUT * math.sin(math.radians(108 - i * 36))) for i, did in enumerate(d_order)}

    for item in df_matrix:
        if item['d'] == 'D11' or item['overlap'] or item['c'] < 5: continue
        x1, y1 = d_pos[item['d']]; x2, y2 = f_pos[item['f']]
        ax1.add_patch(FancyArrowPatch((x1, y1), (x2, y2), connectionstyle='arc3,rad=0.14', arrowstyle='-',
                                      linewidth=0.9 + (item['c'] - 4) / 4.5, linestyle=(0, (4, 2.5)),
                                      color=dom_by_id[item['d']]['color'], alpha=min(0.62, 0.25 + item['c'] / 32.0), zorder=2))

    sorted_ff = sorted(ff_links, key=lambda x: x['c'], reverse=True)
    max_ff = max([x['c'] for x in sorted_ff] + [1])
    for idx, link in enumerate(sorted_ff):
        c = link['c']
        if c < 3: continue
        x1, y1 = f_pos[link['s']]; x2, y2 = f_pos[link['t']]
        lw = 1.2 + (c / max_ff) * 5.2
        ecol, alpha = ('#1d4ed8', 0.80) if c >= 5 else ('#0f766e', 0.56)
        ctrl_x, ctrl_y = ((x1 + x2) / 2) * 0.50, cy + (((y1 + y2) / 2) - cy) * 0.50
        t = np.linspace(0, 1, 50)
        ax1.plot((1-t)**2*x1 + 2*(1-t)*t*ctrl_x + t**2*x2, (1-t)**2*y1 + 2*(1-t)*t*ctrl_y + t**2*y2,
                 color=ecol, linewidth=lw, alpha=alpha, solid_capstyle='round', zorder=3)
        pt = 0.40 if idx % 2 == 0 else 0.56
        lx = (1-pt)**2*x1 + 2*(1-pt)*pt*ctrl_x + pt**2*x2
        ly = (1-pt)**2*y1 + 2*(1-pt)*pt*ctrl_y + pt**2*y2
        ax1.text(lx, ly, f"{c}", fontsize=8.1, fontweight='bold', color='#0f172a', ha='center', va='center', zorder=7,
                 bbox=dict(boxstyle='round,pad=0.17', facecolor='#eff6ff', edgecolor=ecol, linewidth=0.9))

    max_f = max([f['total'] for f in frontiers] + [1])
    for fid in f_order:
        f = front_by_id[fid]; x, y = f_pos[fid]
        r = 0.066 + math.sqrt(f['total'] / max_f) * 0.078
        ax1.add_patch(Circle((x, y), r, facecolor=f['color'], edgecolor='#ffffff', linewidth=2.5, alpha=0.96, zorder=8))
        ax1.add_patch(Circle((x, y), r + 0.011, fill=False, edgecolor=f['color'], linewidth=1.1, alpha=0.35, zorder=7))
        ax1.text(x, y + 0.020, f['mini'], fontsize=8.2, fontweight='bold', color='#ffffff', ha='center', va='center', zorder=9)
        ax1.text(x, y - 0.034, f"{f['total']}篇 ({f['pct']}%)", fontsize=7.2, color='#f8fafc', ha='center', va='center', zorder=9)

    max_d = max([d['total'] for d in domains] + [1])
    for did in d_order:
        d = dom_by_id[did]; x, y = d_pos[did]
        r = 0.076 + math.sqrt(d['total'] / max_d) * 0.048
        ax1.add_patch(Circle((x, y), r, facecolor='#ffffff', edgecolor=d['color'], linewidth=3.2, zorder=8))
        ax1.add_patch(Circle((x, y), r * 0.86, facecolor=d['color'], alpha=0.14, edgecolor='none', zorder=8))
        d_col = '#059669' if d['d5_delta'] > 0 else ('#dc2626' if d['d5_delta'] < -0.5 else '#64748b')
        rev = '*' if ((d['d5_delta'] > 0 and d['d4_delta'] < 0) or (d['d5_delta'] < 0 and d['d4_delta'] > 0)) else ''
        ax1.text(x, y + 0.023, d['short'], fontsize=7.6, fontweight='bold', color='#0f172a', ha='center', va='center', zorder=9)
        ax1.text(x, y - 0.024, f"{d['total']}篇", fontsize=7.6, fontweight='bold', color=d['color'], ha='center', va='center', zorder=9)
        ang = math.atan2(y - cy, x)
        ax1.text(x + (r + 0.095)*math.cos(ang), y + (r + 0.075)*math.sin(ang), f"{d['d5_delta']:+.1f}pp{rev}",
                 fontsize=7.2, fontweight='bold', color=d_col, ha='center', va='center', zorder=9,
                 bbox=dict(boxstyle='round,pad=0.15', facecolor='#f8fafc', edgecolor=d_col, linewidth=0.75, alpha=0.96))

    ax1.text(0, cy, f"N = {N:,}\n多前沿融合 {summary['multi_frontier']} 篇\nCAPM 核心 {summary['capm_core']} 篇",
             fontsize=8.1, fontweight='bold', color='#334155', ha='center', va='center', zorder=9,
             bbox=dict(boxstyle='round,pad=0.30', facecolor='#f8fafc', edgecolor='#cbd5e1', linewidth=1.1, alpha=0.94))

    ax1.legend(handles=[
        Line2D([0], [0], color='#1d4ed8', lw=4.0, label='前沿共現 5 篇以上'),
        Line2D([0], [0], color='#0f766e', lw=2.4, label='前沿共現 3–4 篇'),
        Line2D([0], [0], color='#64748b', lw=1.6, linestyle='--', label='非預設重疊跨主題 (5篇以上)'),
        Line2D([0], [0], marker='o', color='w', markerfacecolor='#1d4ed8', markersize=9, label='內環：八大前沿概念'),
        Line2D([0], [0], marker='o', color='w', markerfacecolor='#fff', markeredgecolor='#059669', markeredgewidth=2.2, markersize=9, label='外環：十大主領域 (附五刊25→26占比差；*表與四刊反向)'),
    ], loc='lower center', bbox_to_anchor=(0.5, 0.006), ncol=2, frameon=True, facecolor='#f8fafc', edgecolor='#e2e8f0', fontsize=7.8)

    # Panel B
    ax2 = fig.add_axes([0.585, 0.385, 0.395, 0.52], facecolor='#ffffff')
    for sp in ['top', 'right']: ax2.spines[sp].set_visible(False)
    for sp in ['bottom', 'left']: ax2.spines[sp].set_color('#cbd5e1')
    cluster_colors = {
        '公司與治理': '#1d4ed8', '定價與衍生品': '#7c3aed', '銀行與中介': '#0284c7', '總體與債市': '#0d9488',
        '家庭與勞動': '#ea580c', '微結構與行為': '#d97706', '氣候與ESG': '#059669', '科技與方法': '#db2777'
    }
    mc_by_id = {m['id']: m for m in micros}
    for lk in micro_links:
        if lk['c'] < 12: continue
        a, b = mc_by_id[lk['s']], mc_by_id[lk['t']]
        ax2.plot([a['x'], b['x']], [a['y'], b['y']], color='#94a3b8', linewidth=0.6 + (lk['c'] - 11) / 8.0, alpha=0.35, zorder=1)
    for m in micros:
        ax2.scatter(m['x'], m['y'], s=55 + m['total'] * 1.9, color=cluster_colors[m['cluster']], alpha=0.84, edgecolors='#ffffff', linewidths=1.5, zorder=4)

    n_mc = len(micros)
    lx = np.array([m['x'] for m in micros], dtype=float)
    ly = np.array([m['y'] + 0.085 for m in micros], dtype=float)
    ox = np.array([m['x'] for m in micros], dtype=float)
    oy = np.array([m['y'] for m in micros], dtype=float)
    lw_box = np.array([0.044 * (len(m['zh']) + 3.0) for m in micros], dtype=float)
    lh_box = np.full(n_mc, 0.118)
    for _ in range(280):
        fx = np.zeros(n_mc); fy = np.zeros(n_mc)
        for i in range(n_mc):
            for j in range(i + 1, n_mc):
                dx, dy = lx[i] - lx[j], ly[i] - ly[j]
                mx, my = (lw_box[i] + lw_box[j]) * 0.52, (lh_box[i] + lh_box[j]) * 0.58
                if abs(dx) < mx and abs(dy) < my:
                    px, py = mx - abs(dx), my - abs(dy)
                    if py <= px:
                        s = 1.0 if dy >= 0 else -1.0; fy[i] += s*py*0.25; fy[j] -= s*py*0.25
                    else:
                        s = 1.0 if dx >= 0 else -1.0; fx[i] += s*px*0.22; fx[j] -= s*px*0.22
        lx = np.clip(lx + fx + (ox - lx)*0.045, -1.02, 1.02)
        ly = np.clip(ly + fy + (oy - ly)*0.045, -1.12, 1.15)
    for i, m in enumerate(micros):
        dist = math.hypot(lx[i] - ox[i], ly[i] - oy[i])
        ax2.annotate(f"{m['zh']}({m['total']})", xy=(ox[i], oy[i]), xytext=(lx[i], ly[i]),
                     fontsize=7.0, fontweight='bold' if m['total'] >= 95 else 'normal', color='#0f172a', ha='center', va='center', zorder=6,
                     arrowprops=dict(arrowstyle='-', color='#94a3b8', lw=0.65, alpha=0.75) if dist > 0.09 else None,
                     bbox=dict(boxstyle='round,pad=0.12', facecolor='#ffffff', edgecolor='#e2e8f0', linewidth=0.45, alpha=0.88))
    ax2.axhline(0, color='#e2e8f0', linestyle=':', lw=1.0, zorder=0); ax2.axvline(0, color='#e2e8f0', linestyle=':', lw=1.0, zorder=0)
    ax2.set_xlim(-1.32, 1.32); ax2.set_ylim(-1.24, 1.26); ax2.set_xticks([]); ax2.set_yticks([])
    ax2.set_title('B. 28 大財金微觀概念二維空間投影（全語料 Classical MDS 共現輪廓距離）', fontsize=11.3, fontweight='bold', color='#0f172a', loc='left', pad=10)
    ax2.set_xlabel(f"MDS 維度 1（正特徵值 {summary['mds_var'][0]}%）× 維度 2（{summary['mds_var'][1]}%；合計 {summary['mds_var'][0]+summary['mds_var'][1]:.1f}%；Shepard ρ={summary['mds_shepard']}；無固定方向語意）", fontsize=7.9, color='#475569')
    ax2.legend(handles=[Line2D([0],[0],marker='o',color='w',markerfacecolor=c,markersize=7,label=k) for k,c in cluster_colors.items()],
               loc='lower center', bbox_to_anchor=(0.5, -0.18), ncol=4, frameon=True, facecolor='#f8fafc', edgecolor='#e2e8f0', fontsize=7.5)

    # Panel C
    ax3 = fig.add_axes([0.585, 0.045, 0.395, 0.242], facecolor='#ffffff'); ax3.axis('off')
    ax3.add_patch(FancyBboxPatch((0,0),1,1,boxstyle='round,pad=0.01,rounding_size=0.03',facecolor='#ffffff',edgecolor='#e2e8f0',lw=1.2,transform=ax3.transAxes))
    ax3.text(0.03, 0.875, 'C. 前沿標註深度結構、高共現雙前沿與年度雙口徑基準（Codex 口徑校準）', fontsize=10.9, fontweight='bold', color='#0f172a', transform=ax3.transAxes)
    mh = summary['multi_hist']
    v0, v1, v2 = mh.get('0',0), mh.get('1',0), mh.get('2',0)
    v34 = sum(v for k, v in mh.items() if int(k) >= 3)
    left_x = 0.03
    for v, lb, col in zip([v0,v1,v2+v34], [f'無前沿標籤\n{v0} ({v0/N*100:.1f}%)',f'單一前沿\n{v1} ({v1/N*100:.1f}%)',f'多前沿\n{v2+v34}'], ['#94a3b8','#38bdf8','#1d4ed8']):
        w = 0.94 * (v / N)
        ax3.add_patch(FancyBboxPatch((left_x, 0.635), max(w-0.003, 0.015), 0.16, boxstyle='round,pad=0,rounding_size=0.015', facecolor=col, edgecolor='#fff', lw=1.0, transform=ax3.transAxes))
        if w > 0.11: ax3.text(left_x+w/2, 0.715, lb, fontsize=7.5, fontweight='bold', color='#fff', ha='center', va='center', transform=ax3.transAxes)
        left_x += w
    ax3.text(0.97, 0.822, f'多前沿融合：{v2+v34} 篇（雙重 {v2}｜三重 {v34}）', fontsize=7.3, fontweight='bold', color='#1d4ed8', ha='right', va='bottom', transform=ax3.transAxes)

    top6_lines = [f"{i+1}. {front_by_id[lk['s']]['mini']} × {front_by_id[lk['t']]['mini']}：{lk['c']} 篇 (Lift {lk['lift']:.2f}x)" for i, lk in enumerate(sorted_ff[:6])]
    ax3.add_patch(FancyBboxPatch((0.03,0.055),0.455,0.52,boxstyle='round,pad=0.01,rounding_size=0.02',facecolor='#eff6ff',edgecolor='#bfdbfe',lw=1.0,transform=ax3.transAxes))
    ax3.text(0.05, 0.495, '【探索性高共現】雙前沿結合 TOP 6', fontsize=8.4, fontweight='bold', color='#1e3a8a', transform=ax3.transAxes)
    ax3.text(0.05, 0.425, '\n'.join(top6_lines), fontsize=7.4, color='#1e293b', va='top', linespacing=1.45, transform=ax3.transAxes)

    info_lines = [
        f"• 五刊母數：2025={summary['y25_5']} vs 2026={summary['y26_5']}",
        f"• 排除 RFS 四刊：2025={summary['y25_4']} vs 2026={summary['y26_4']}",
        f"• 資本資產定價核心：{summary['capm_core']} 篇（分六大主軸）",
        "• 每月月底自動抓取五刊新文並重建圖譜",
        "• 僅 5 篇以上且 Lift>=1.5x 視為探索性高共現",
    ]
    ax3.add_patch(FancyBboxPatch((0.515,0.055),0.455,0.52,boxstyle='round,pad=0.01,rounding_size=0.02',facecolor='#ecfdf5',edgecolor='#a7f3d0',lw=1.0,transform=ax3.transAxes))
    ax3.text(0.535, 0.495, '【雙口徑校準】統計克制與同步狀態', fontsize=8.4, fontweight='bold', color='#065f46', transform=ax3.transAxes)
    ax3.text(0.535, 0.425, '\n'.join(info_lines), fontsize=7.4, color='#1e293b', va='top', linespacing=1.45, transform=ax3.transAxes)

    fig.savefig(FIG1_OUT_PATH, dpi=220, facecolor='#f8fafc')
    plt.close(fig)

    # --- FIGURE 2 ---
    fig2, (axL, axR) = plt.subplots(1, 2, figsize=(20.5, 10.2), dpi=220, facecolor='#f8fafc', gridspec_kw={'width_ratios': [1.18, 1.0], 'wspace': 0.25})
    fig2.text(0.03, 0.955, f"{yr_span} 國際五大財金頂刊：十大主研究領域 × 前沿概念與實證方法「雙維結合矩陣」（N = {N:,}）", fontsize=17.5, fontweight='bold', color='#0f172a')
    fig2.text(0.03, 0.923, f"左圖：主領域 × 前沿概念滲透率（黑框為預設語意重疊配對；橘虛框為非預設跨主題 8 篇以上）；右圖：具方法標註 {summary['with_method']:,} 篇（總標籤 {summary['method_mentions']:,} 個；摘要完整覆蓋 {summary['full_abs']/N*100:.1f}%）", fontsize=10.0, color='#475569')

    dom_ids = [d['id'] for d in domains]
    front_ids = [f['id'] for f in frontiers]
    meth_ids = [m['id'] for m in methods]
    df_lk = {(x['d'], x['f']): x for x in df_matrix}
    dm_lk = {(x['d'], x['m']): x['c'] for x in dm_matrix}

    mat_df_cnt = np.array([[df_lk[(d, f)]['c'] for f in front_ids] for d in dom_ids])
    mat_df_pct = np.array([[df_lk[(d, f)]['pct_d'] for f in front_ids] for d in dom_ids])
    mat_df_ov = np.array([[df_lk[(d, f)]['overlap'] for f in front_ids] for d in dom_ids])

    imL = axL.imshow(mat_df_pct, cmap='YlGnBu', aspect='auto', vmin=0, vmax=50)
    axL.set_xticks(range(len(front_ids))); axL.set_xticklabels([f"{f['mini']}\n({f['total']})" for f in frontiers], fontsize=8.8, fontweight='bold', color='#1e293b', rotation=22, ha='right')
    axL.set_yticks(range(len(dom_ids))); axL.set_yticklabels([f"{d['short']}\n(n={d['total']})" for d in domains], fontsize=9.2, fontweight='bold', color='#0f172a')
    axL.set_title('A. 十大主研究領域 × 八大前沿概念滲透熱力圖（佔各主領域 %）', fontsize=12.1, fontweight='bold', color='#0f172a', pad=14, loc='left')
    for i in range(len(dom_ids)):
        for j in range(len(front_ids)):
            cnt, pct = int(mat_df_cnt[i,j]), float(mat_df_pct[i,j])
            axL.text(j, i, '—' if cnt == 0 else f"{cnt}\n({pct:.0f}%)", ha='center', va='center', fontsize=8.1,
                     fontweight='bold' if (cnt >= 8 or mat_df_ov[i,j]) else 'normal', color='#cbd5e1' if cnt == 0 else ('#fff' if pct >= 28 else '#0f172a'))
            if mat_df_ov[i,j]: axL.add_patch(mpatches.Rectangle((j-0.48, i-0.48), 0.96, 0.96, fill=False, edgecolor='#0f172a', lw=2.2, zorder=5))
            elif cnt >= 8: axL.add_patch(mpatches.Rectangle((j-0.46, i-0.46), 0.92, 0.92, fill=False, edgecolor='#f59e0b', lw=1.8, linestyle='--', zorder=4))
    fig2.colorbar(imL, ax=axL, fraction=0.032, pad=0.02).set_label('領域內滲透率 (%)', fontsize=9, color='#475569')
    axL.text(0.0, -0.175, '[實黑框]＝預設語意重疊配對（編輯規則）   ｜   [橘虛框]＝非預設重疊跨主題探索熱點（8 篇以上）', transform=axL.transAxes, fontsize=8.7, fontweight='bold', color='#334155')

    mat_dm_cnt = np.array([[dm_lk[(d, m)] for m in meth_ids] for d in dom_ids])
    row_sums = np.maximum(mat_dm_cnt.sum(axis=1, keepdims=True), 1)
    mat_dm_pct = mat_dm_cnt / row_sums * 100.0
    imR = axR.imshow(mat_dm_pct, cmap='OrRd', aspect='auto', vmin=0, vmax=50)
    axR.set_xticks(range(len(meth_ids))); axR.set_xticklabels([f"{m['short']}\n({m['total']})" for m in methods], fontsize=8.8, fontweight='bold', color='#1e293b', rotation=22, ha='right')
    axR.set_yticks(range(len(dom_ids))); axR.set_yticklabels([d['short'] for d in domains], fontsize=9.0, color='#334155')
    axR.set_title('B. 十大主研究領域 × 七大實證方法與資料熱力圖（佔各領域方法總標籤 %）', fontsize=12.1, fontweight='bold', color='#0f172a', pad=14, loc='left')
    for i in range(len(dom_ids)):
        for j in range(len(meth_ids)):
            cnt, pct = int(mat_dm_cnt[i,j]), float(mat_dm_pct[i,j])
            axR.text(j, i, '0' if cnt == 0 else f"{cnt}\n({pct:.0f}%)", ha='center', va='center', fontsize=8.2,
                     fontweight='bold' if pct >= 20 else 'normal', color='#cbd5e1' if cnt == 0 else ('#fff' if pct >= 28 else '#0f172a'))
    fig2.colorbar(imR, ax=axR, fraction=0.036, pad=0.02).set_label('領域內方法標籤佔比 (%)', fontsize=9, color='#475569')
    axR.text(0.0, -0.175, '★ 註：每格 % 分母為該領域方法總標籤數（單篇可複選）；未標註屬摘要未明示，不可推論未使用該方法', transform=axR.transAxes, fontsize=8.4, fontweight='bold', color='#9a3412')

    fig2.subplots_adjust(left=0.105, right=0.96, top=0.865, bottom=0.165)
    fig2.savefig(FIG2_OUT_PATH, dpi=220, facecolor='#f8fafc')
    plt.close(fig2)
    print(f"[Charts] Generated {FIG1_OUT_PATH.name} and {FIG2_OUT_PATH.name}")


def render_atlas_html(meta, papers_slim):
    roadmap = json.loads(ROADMAP_PATH.read_text(encoding='utf-8'))
    meta_for_html = {
        'summary': meta['summary'],
        'journals': meta['journals'],
        'domains': meta['domains'],
        'frontiers': meta['frontiers'],
        'methods': meta['methods'],
        'micro_concepts': meta['micro_concepts'],
        'roadmap': roadmap,
    }
    tmpl = ATLAS_TEMPLATE_PATH.read_text(encoding='utf-8')
    html = tmpl.replace('__EMBEDDED_META__', json.dumps(meta_for_html, ensure_ascii=False, separators=(',', ':')))
    html = html.replace('__EMBEDDED_PAPERS__', json.dumps(papers_slim, ensure_ascii=False, separators=(',', ':')))
    ATLAS_OUT_PATH.write_text(html, encoding='utf-8')
    print(f"[Atlas] Rebuilt {ATLAS_OUT_PATH.name} ({ATLAS_OUT_PATH.stat().st_size / 1024:.1f} KB)")


def update_portal_counts(total_n, full_abs_n):
    if not PORTAL_INDEX_PATH.exists():
        return
    text = PORTAL_INDEX_PATH.read_text(encoding='utf-8')
    text_new = re.sub(r'五大頂刊 ‧ N=[0-9,]+', f'五大頂刊 ‧ N={total_n:,}', text)
    text_new = re.sub(r'五大財金頂刊（N=[0-9,]+）', f'五大財金頂刊（N={total_n:,}）', text_new)
    text_new = re.sub(r'下載論文總表 [0-9,]+ 篇 \(\.xlsx\)', f'下載最新論文總表 {total_n:,} 篇 (.xlsx)', text_new)
    text_new = re.sub(r'下載最新財金論文總表 [0-9,]+ 篇 \(\.xlsx\)', f'下載最新財金論文總表 {total_n:,} 篇 (.xlsx)', text_new)
    if text_new != text:
        PORTAL_INDEX_PATH.write_text(text_new, encoding='utf-8')
        print(f"[Portal] Updated finance counts in {PORTAL_INDEX_PATH.name} -> N={total_n:,}")


def main():
    parser = argparse.ArgumentParser(description='Monthly update for Finance Top-5 Journals Concept Atlas')
    parser.add_argument('--rebuild-only', action='store_true', help='Skip API crawl; rebuild outputs from existing Excel')
    parser.add_argument('--lookback-days', type=int, default=90, help='Days to look back on Crossref per journal')
    parser.add_argument('--mode', default='manual', help='Run mode label')
    parser.add_argument('--check-month-end', action='store_true', help='Exit 0 unless today (Asia/Taipei) is last day of month')
    args = parser.parse_args()

    now_tp = datetime.datetime.now(TAIPEI_TZ)
    if args.check_month_end:
        if (now_tp + datetime.timedelta(days=1)).day != 1:
            print(f"[Guard] Today ({now_tp.strftime('%Y-%m-%d %H:%M %Z')}) is NOT the last day of the month. Skipping.")
            return

    headers, records = load_existing_rows()
    existing_dois = {str(r[13] or '').strip().lower() for r in records if r[13]}

    added_rows, added_by_journal = [], {}
    if not args.rebuild_only:
        added_rows, added_by_journal = fetch_new_papers(existing_dois, lookback_days=args.lookback_days)
        if added_rows:
            records.extend(added_rows)
            records.sort(key=lambda r: (str(r[2] or ''), str(r[0] or ''), str(r[13] or '')), reverse=True)
            print(f"[Merge] Added {len(added_rows)} new articles! New total = {len(records):,}")
        else:
            print(f"[Merge] No brand-new DOIs found beyond existing {len(records):,} articles.")

    sync_history = []
    if UPDATE_LOG_PATH.exists():
        try:
            sync_history = json.loads(UPDATE_LOG_PATH.read_text(encoding='utf-8')).get('history', [])
        except Exception:
            sync_history = []

    run_entry = {
        'timestamp': now_tp.strftime('%Y-%m-%d %H:%M UTC+8'),
        'last_updated_date': now_tp.strftime('%Y-%m-%d'),
        'added_total': len(added_rows),
        'added_by_journal': added_by_journal,
        'total_papers': len(records),
        'mode': args.mode,
    }
    sync_history.insert(0, run_entry)
    sync_history = sync_history[:36]
    UPDATE_LOG_PATH.write_text(json.dumps({'latest': run_entry, 'history': sync_history}, ensure_ascii=False, indent=2), encoding='utf-8')

    save_canonical_excel(headers, records, sync_history)
    capm_axis_map = json.loads(CAPM_MAP_PATH.read_text(encoding='utf-8'))
    meta, papers_slim = build_analytics_payload(records, capm_axis_map, run_entry)
    render_atlas_html(meta, papers_slim)
    render_static_pngs(meta)
    update_portal_counts(len(records), meta['summary']['full_abs'])
    print(f"[DONE] Finance monthly sync complete! Total={len(records):,}, Added=+{len(added_rows)}")


if __name__ == '__main__':
    main()
