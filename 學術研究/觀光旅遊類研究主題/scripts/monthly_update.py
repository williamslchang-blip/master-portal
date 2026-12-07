#!/usr/bin/env python3
"""
Monthly Automated Journal Crawler & Concept Atlas Rebuilder
Seven Top SSCI Tourism & Hospitality Journals:
  Core 5: TM, JTR, ATR, IJHM, IJCHM
  Extended 2: JST, JHMM

Data Sources:
  - Crossref REST API (by official journal ISSN)
  - OpenAlex REST API (abstract & topic enrichment)

Outputs (all inside 學術研究/觀光旅遊類研究主題/):
  - 七大觀光餐旅期刊論文總表_最新.xlsx  (growing canonical workbook)
  - index.html                          (interactive 6-tab concept atlas)
  - 圖1_2025-2026_觀光餐旅研究概念分配與跨領域結合網絡圖.png
  - 圖2_2025-2026_主研究領域×前沿概念×實證方法結合熱力矩陣.png
  - update_log.json                     (sync history & latest run summary)
"""

import argparse
import datetime
import json
import math
import os
import re
import sys
import time
import urllib.error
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

BASELINE_XLSX = PROJECT_DIR / '2025-2026_七大觀光餐旅期刊論文總表_2386篇.xlsx'
CANONICAL_XLSX = PROJECT_DIR / '七大觀光餐旅期刊論文總表_最新.xlsx'
UPDATE_LOG_PATH = PROJECT_DIR / 'update_log.json'
ATLAS_TEMPLATE_PATH = SCRIPT_DIR / 'atlas_template.html'
ATLAS_OUT_PATH = PROJECT_DIR / 'index.html'
FIG1_OUT_PATH = PROJECT_DIR / '圖1_2025-2026_觀光餐旅研究概念分配與跨領域結合網絡圖.png'
FIG2_OUT_PATH = PROJECT_DIR / '圖2_2025-2026_主研究領域×前沿概念×實證方法結合熱力矩陣.png'
PORTAL_INDEX_PATH = PORTAL_DIR / 'index.html'

USER_AGENT = 'MasterPortalTourismAtlas/1.0 (https://williamslchang-blip.github.io/master-portal/; mailto:research-bot@users.noreply.github.com)'

JOURNAL_SPECS = [
    {'code': 'TM',    'tier': '核心五大', 'b4': True,  'issn': '0261-5177', 'name': 'Tourism Management'},
    {'code': 'JTR',   'tier': '核心五大', 'b4': False, 'issn': '0047-2875', 'name': 'Journal of Travel Research'},
    {'code': 'ATR',   'tier': '核心五大', 'b4': True,  'issn': '0160-7383', 'name': 'Annals of Tourism Research'},
    {'code': 'IJHM',  'tier': '核心五大', 'b4': True,  'issn': '0278-4319', 'name': 'International Journal of Hospitality Management'},
    {'code': 'IJCHM', 'tier': '核心五大', 'b4': True,  'issn': '0959-6119', 'name': 'International Journal of Contemporary Hospitality Management'},
    {'code': 'JST',   'tier': '延伸專刊', 'b4': False, 'issn': '0966-9582', 'name': 'Journal of Sustainable Tourism'},
    {'code': 'JHMM',  'tier': '延伸專刊', 'b4': False, 'issn': '1936-8623', 'name': 'Journal of Hospitality Marketing & Management'},
]
BALANCED_4 = {j['code'] for j in JOURNAL_SPECS if j['b4']}
JOURNAL_ORDER = [j['code'] for j in JOURNAL_SPECS]

NON_ARTICLE_TITLE_RE = re.compile(
    r'^(editorial\b|corrigendum\b|erratum\b|retraction\b|withdrawal\b|book review\b|'
    r'call for papers\b|preface\b|foreword\b|editorial board\b|list of reviewers\b|'
    r'acknowledg(e)?ment of reviewers|in memoriam\b|obituary\b|correction to\b|'
    r'table of contents\b|author index\b|subject index\b|guest editorial\b)',
    re.I
)

DOMAIN_META = {
    'Sustainable Tourism, Climate, ESG & Food Waste': {'id': 'D01', 'short': '永續氣候與ESG', 'zh': '永續觀光、氣候變遷、ESG 與食物浪費', 'color': '#10b981', 'cluster': '永續與治理'},
    'AI, Service Robots & Smart Digital Tech': {'id': 'D02', 'short': 'AI與智慧機器人', 'zh': 'AI、服務機器人與智慧數位科技', 'color': '#3b82f6', 'cluster': 'AI與數位科技'},
    'Consumer Behavior, Service Experience & Dining': {'id': 'D03', 'short': '消費行為與體驗', 'zh': '消費者行為、服務體驗與餐飲管理', 'color': '#f59e0b', 'cluster': '消費與行銷'},
    'Hospitality OB, HR, Employees & Leadership': {'id': 'D04', 'short': '組織行為與員工', 'zh': '餐旅組織行為、人資、第一線員工與領導', 'color': '#ec4899', 'cluster': '人資與福祉'},
    'Theory, Research Methodology & Critical Tourism': {'id': 'D05', 'short': '理論方法與批判', 'zh': '理論建構、研究方法論與批判觀光研究', 'color': '#8b5cf6', 'cluster': '理論與策略'},
    'Destination Management, Heritage, Culture & Residents': {'id': 'D06', 'short': '目的地與文化遺產', 'zh': '目的地管理、文化遺產與居民態度', 'color': '#14b8a6', 'cluster': '永續與治理'},
    'Crisis, Resilience, Safety, Health & Well-Being': {'id': 'D07', 'short': '危機韌性與福祉', 'zh': '危機韌性、安全風險與健康療癒福祉', 'color': '#ef4444', 'cluster': '人資與福祉'},
    'Digital Marketing, Social Media, Reviews & Influencers': {'id': 'D08', 'short': '數位行銷與社群', 'zh': '數位行銷、社群媒體、線上評論與網紅', 'color': '#f97316', 'cluster': '消費與行銷'},
    'Tourism Economics, Forecasting, Revenue & Finance': {'id': 'D09', 'short': '觀光經濟與財金', 'zh': '觀光經濟、需求預測、收益管理與餐旅財務', 'color': '#0ea5e9', 'cluster': '經濟與平台'},
    'Sharing Economy, Platforms (Airbnb/OTA) & Entrepreneurship': {'id': 'D10', 'short': '共享經濟與平台', 'zh': '共享經濟、平台（Airbnb/OTA）與創業', 'color': '#6366f1', 'cluster': '經濟與平台'},
    'Other / General Tourism & Hospitality': {'id': 'D11', 'short': '其他綜合議題', 'zh': '其他／綜合觀光餐旅議題', 'color': '#64748b', 'cluster': '理論與策略'},
}

FRONTIER_META = {
    'Sustainability, Climate, Carbon & Food Waste': {'id': 'F01', 'short': '永續・氣候・碳排・廚餘', 'mini': '永續氣候廚餘', 'color': '#059669'},
    'AI / Generative AI / LLM & Service Robots': {'id': 'F02', 'short': 'AI・生成式AI・服務機器人', 'mini': 'AI與機器人', 'color': '#2563eb'},
    'Social Media, Influencers, UGC & Short-Video/Livestream': {'id': 'F03', 'short': '社群・網紅・UGC・短影音', 'mini': '社群UGC網紅', 'color': '#ea580c'},
    'Well-being, Wellness, Solo, Senior & Accessible Tourism': {'id': 'F04', 'short': '療癒福祉・銀髮・獨旅・無障礙', 'mini': '療癒銀髮獨旅', 'color': '#d946ef'},
    'Crisis Resilience, Geopolitics & Climate/Safety Shocks': {'id': 'F05', 'short': '危機韌性・地緣政治・極端衝擊', 'mini': '危機韌性衝擊', 'color': '#dc2626'},
    'Employee Well-being, Burnout & AI Technostress': {'id': 'F06', 'short': '員工福祉・倦怠・AI科技壓力', 'mini': '員工AI壓力', 'color': '#db2777'},
    'Sharing Economy, Airbnb, OTAs & Food Delivery': {'id': 'F07', 'short': '共享經濟・Airbnb・OTA・外送', 'mini': '共享OTA外送', 'color': '#4f46e5'},
    'VR / AR / Metaverse & Immersive Tech': {'id': 'F08', 'short': 'VR・AR・元宇宙沉浸科技', 'mini': 'VR/AR元宇宙', 'color': '#0891b2'},
}

METHOD_META = {
    'Qualitative (Interviews / Ethnography / Netnography)': {'id': 'M01', 'short': '質性訪談/民族誌', 'color': '#8b5cf6'},
    'SEM / PLS-SEM / Quantitative Survey': {'id': 'M02', 'short': 'SEM/問卷量化', 'color': '#f59e0b'},
    'fsQCA / Mixed-Methods / Meta-Analysis & Review': {'id': 'M03', 'short': 'fsQCA/混合/統合', 'color': '#10b981'},
    'Experiments (Scenario / Lab / Field / RCT)': {'id': 'M04', 'short': '實驗法/Field RCT', 'color': '#ef4444'},
    'Big Data / UGC / Text & Visual Analytics': {'id': 'M05', 'short': '大數據/文本視覺', 'color': '#3b82f6'},
    'Machine Learning / Deep Learning / LLM & Forecasting': {'id': 'M06', 'short': '機器學習/LLM預測', 'color': '#06b6d4'},
    'Causal Inference / Panel / Archival / Longitudinal Data': {'id': 'M07', 'short': '因果推論/次級面板', 'color': '#ec4899'},
}

NATIVE_PAIRS = {
    ('D01', 'F01'), ('D02', 'F02'), ('D08', 'F03'),
    ('D07', 'F04'), ('D07', 'F05'), ('D04', 'F06'), ('D10', 'F07'),
}

# Automated classifiers for newly crawled papers (existing curated rows are preserved verbatim!)
DOMAIN_RULES = [
    ('Sustainable Tourism, Climate, ESG & Food Waste',
     re.compile(r'\b(sustainab|climate change|carbon|decarbon|net.?zero|esg\b|greenwashing|food waste|plate waste|pro-environmental|green hotel|eco-?friendly|circular economy|biodiversity|conservation|ecotourism|eco-tourism|emissions?)\b', re.I)),
    ('AI, Service Robots & Smart Digital Tech',
     re.compile(r'\b(artificial intelligence|\bai\b|generative ai|genai|chatgpt|large language model|llm|service robot|robotic|human-robot|chatbot|virtual reality|augmented reality|metaverse|smart tourism|smart hotel|digital twin|automation|algorithmic|blockchain)\b', re.I)),
    ('Hospitality OB, HR, Employees & Leadership',
     re.compile(r'\b(employee|frontline|worker|staff|leadership|supervisor|burnout|emotional labor|emotional exhaustion|turnover intention|work engagement|job satisfaction|job insecurity|organizational citizenship|human resource|workplace|hospitality talent|quiet quitting|technostress)\b', re.I)),
    ('Digital Marketing, Social Media, Reviews & Influencers',
     re.compile(r'\b(social media|influencer|online review|user-generated content|\bugc\b|ewom|electronic word|livestream|live-?streaming|short-?form video|tiktok|douyin|instagram|youtube|xiaohongshu|tripadvisor|virtual influencer|celebrity endorsement|vlog)\b', re.I)),
    ('Sharing Economy, Platforms (Airbnb/OTA) & Entrepreneurship',
     re.compile(r'\b(airbnb|peer-to-peer|p2p accommodation|short-term rental|sharing economy|home-sharing|online travel agenc|\bota\b|\botas\b|food delivery|expedia|booking\.com|entrepreneurship|platform economy|gig worker)\b', re.I)),
    ('Tourism Economics, Forecasting, Revenue & Finance',
     re.compile(r'\b(demand forecasting|tourism demand|tourism economics|revpar|revenue management|dynamic pricing|financial performance|firm value|stock return|reits?|capital structure|profitability|occupancy rate|macroeconomic|exchange rate|inbound tourism|economic impact|pricing strategy|mergers?\s+and\s+acquisitions?|economic convergence|gdp\b|corporate finance|valuation)\b', re.I)),
    ('Crisis, Resilience, Safety, Health & Well-Being',
     re.compile(r'\b(resilience|crisis|covid-19|pandemic|disaster|wildfire|geopolitic|terrorism|war\b|risk perception|safety|well-?being|wellness|healing|mental health|solo travel|senior touris|elderly|accessible tourism|disabilit|restorative)\b', re.I)),
    ('Destination Management, Heritage, Culture & Residents',
     re.compile(r'\b(destination|heritage|authenticity|overtourism|resident attitude|host community|local resident|cultural tourism|indigenous|rural tourism|national park|museum|place attachment|dmo\b|gentrification)\b', re.I)),
    ('Consumer Behavior, Service Experience & Dining',
     re.compile(r'\b(consumer|customer|tourist experience|guest experience|dining|restaurant|gastronomy|culinary|luxury hotel|service failure|service recovery|satisfaction|loyalty|willingness to pay|purchase intention|value co-creation|tipping|menu|brand equity)\b', re.I)),
    ('Theory, Research Methodology & Critical Tourism',
     re.compile(r'\b(methodology|scale development|bibliometric|systematic review|meta-analysis|conceptual framework|critical tourism|epistemolog|ethnograph|postcolonial|feminist|gender|power relations|theory building|research agenda|literature review)\b', re.I)),
]

FRONTIER_RULES = [
    ('Sustainability, Climate, Carbon & Food Waste',
     re.compile(r'\b(sustainab|climate|carbon|decarbon|net.?zero|esg\b|greenwashing|food waste|plate waste|pro-environmental|green behavior|green hotel|eco-?friendly|circular economy|emissions?|biodiversity)\b', re.I)),
    ('AI / Generative AI / LLM & Service Robots',
     re.compile(r'\b(artificial intelligence|\bai\b|generative ai|genai|chatgpt|large language model|llms?|service robot|robotic|human-robot|chatbot|anthropomorph|algorithmic|gpt-?4)\b', re.I)),
    ('Social Media, Influencers, UGC & Short-Video/Livestream',
     re.compile(r'\b(social media|influencer|online review|user-generated content|\bugc\b|ewom|livestream|live-?streaming|short-?form video|short video|tiktok|douyin|instagram|youtube|xiaohongshu|tripadvisor|yelp|vlog)\b', re.I)),
    ('Well-being, Wellness, Solo, Senior & Accessible Tourism',
     re.compile(r'\b(well-?being|wellness|healing|mindfulness|mental health|restorative|solo travel|senior touris|elderly|aging|accessible tourism|disabilit|inclusive tourism|women travel|female travel)\b', re.I)),
    ('Crisis Resilience, Geopolitics & Climate/Safety Shocks',
     re.compile(r'\b(resilience|crisis|covid-19|pandemic|disaster|wildfire|extreme weather|heatwave|geopolitic|terrorism|war\b|conflict|shock|safety risk|risk perception)\b', re.I)),
    ('Employee Well-being, Burnout & AI Technostress',
     re.compile(r'\b(employee well-?being|burnout|emotional exhaustion|emotional labor|technostress|workplace stress|job insecurity|turnover intention|quiet quitting|abusive supervision|work-family|frontline.*stress)\b', re.I)),
    ('Sharing Economy, Airbnb, OTAs & Food Delivery',
     re.compile(r'\b(airbnb|peer-to-peer|p2p accommodation|short-term rental|sharing economy|home-sharing|online travel agenc|\bota\b|\botas\b|food delivery|booking\.com|expedia)\b', re.I)),
    ('VR / AR / Metaverse & Immersive Tech',
     re.compile(r'\b(virtual reality|augmented reality|metaverse|immersive|digital twin|mixed reality|\bvr\b|\bar\b|360-degree)\b', re.I)),
]

METHOD_RULES = [
    ('Qualitative (Interviews / Ethnography / Netnography)',
     re.compile(r'\b(qualitative|semi-structured interview|in-depth interview|ethnograph|netnograph|grounded theory|focus group|thematic analysis|phenomenolog|case study|narrative inquiry)\b', re.I)),
    ('SEM / PLS-SEM / Quantitative Survey',
     re.compile(r'\b(structural equation|pls-sem|sem\b|questionnaire|survey data|survey of|confirmatory factor|cfa\b|moderated mediation|process macro|hayes|likert)\b', re.I)),
    ('fsQCA / Mixed-Methods / Meta-Analysis & Review',
     re.compile(r'\b(fsqca|fuzzy-set|mixed-?method|multi-method|meta-analysis|systematic review|bibliometric|scoping review|umbrella review|content analysis)\b', re.I)),
    ('Experiments (Scenario / Lab / Field / RCT)',
     re.compile(r'\b(experiment|experimental|randomized|rct\b|scenario-based|vignette|between-subjects|within-subjects|field experiment|lab study|quasi-experiment|2\s*[x×]\s*2)\b', re.I)),
    ('Big Data / UGC / Text & Visual Analytics',
     re.compile(r'\b(big data|text mining|topic model|lda\b|sentiment analysis|natural language processing|\bnlp\b|computer vision|image analytics|multimodal|web scraping|social media data|online reviews?.*analy)\b', re.I)),
    ('Machine Learning / Deep Learning / LLM & Forecasting',
     re.compile(r'\b(machine learning|deep learning|neural network|random forest|xgboost|shap\b|lstm|transformer|bert\b|forecasting model|double machine learning|large language model.*classif|gpt-?4.*analy)\b', re.I)),
    ('Causal Inference / Panel / Archival / Longitudinal Data',
     re.compile(r'\b(difference-in-differences|\bdid\b|synthetic control|instrumental variable|propensity score|regression discontinuity|event study|panel data|panel regression|longitudinal|archival data|fixed effects|compustat|crsp|inside airbnb)\b', re.I)),
]

MICRO_CONCEPTS = [
    ('生成式AI與LLM', 'GenAI / LLM', '科技與數位', r'\b(generative ai|genai|chatgpt|large language model|llms?|gpt-?4|ai chatbot|prompt)\b'),
    ('服務機器人與人機互動', 'Service Robots & HRI', '科技與數位', r'\b(service robot|robotic|human-robot|anthropomorph|cobots?|automated service)\b'),
    ('VR/AR與元宇宙沉浸', 'VR / AR / Metaverse', '科技與數位', r'\b(virtual reality|augmented reality|metaverse|immersive|digital twin|mixed reality|\bvr\b|\bar\b)\b'),
    ('智慧觀光與演算法治理', 'Smart Tourism & Algorithms', '科技與數位', r'\b(smart tourism|smart hotel|algorithmic|big data|machine learning|deep learning|neural network)\b'),
    ('氣候變遷與碳排放', 'Climate & Carbon', '永續與環境', r'\b(climate change|carbon emission|decarbon|net.?zero|greenhouse|global warming|extreme weather|carbon footprint)\b'),
    ('永續觀光與ESG治理', 'Sustainability & ESG', '永續與環境', r'\b(sustainable tourism|sustainability|\besg\b|greenwashing|corporate social responsibility|\bcsr\b|sdgs?)\b'),
    ('食物浪費與循環經濟', 'Food Waste & Circular', '永續與環境', r'\b(food waste|plate waste|circular economy|zero waste|surplus food|plastic waste)\b'),
    ('親環境與綠色行為', 'Pro-Environmental Behavior', '永續與環境', r'\b(pro-environmental|green behavior|green behaviour|eco-friendly|green consumption|environmental awareness|green hotel)\b'),
    ('過度旅遊與居民態度', 'Overtourism & Residents', '目的地與治理', r'\b(overtourism|resident attitude|host community|community support|local resident|gentrification|carrying capacity)\b'),
    ('文化遺產與真實性', 'Heritage & Authenticity', '目的地與治理', r'\b(heritage|authenticity|cultural tourism|intangible cultural|indigenous|museum|gastronomy|culinary)\b'),
    ('鄉村與生態自然觀光', 'Rural & Eco-Tourism', '目的地與治理', r'\b(rural tourism|ecotourism|eco-tourism|national park|wildlife|nature-based|protected area|agritourism)\b'),
    ('目的地品牌與治理', 'Destination Branding & Gov.', '目的地與治理', r'\b(destination image|destination brand|destination management|destination competitiveness|place attachment|dmo)\b'),
    ('線上評論與UGC情緒', 'Online Reviews & UGC', '行銷與平台', r'\b(online review|user-generated content|\bugc\b|tripadvisor|yelp|electronic word|ewom|sentiment analysis)\b'),
    ('網紅行銷與直播短影音', 'Influencers & Short-Video', '行銷與平台', r'\b(influencer|livestream|live-?streaming|short-?form video|short video|tiktok|douyin|vlog|xiaohongshu|instagram|virtual influencer)\b'),
    ('Airbnb與共享旅宿', 'Airbnb & P2P Sharing', '行銷與平台', r'\b(airbnb|peer-to-peer|p2p accommodation|short-term rental|sharing economy|home-sharing)\b'),
    ('OTA與外送平台競爭', 'OTA & Food Delivery', '行銷與平台', r'\b(online travel agenc|\bota\b|\botas\b|food delivery|online food|booking\.com|expedia|platform pricing)\b'),
    ('第一線員工福祉與倦怠', 'Employee Burnout & Well-being', '組織與人資', r'\b(burnout|emotional exhaustion|emotional labor|employee well-being|workplace stress|technostress|quiet quitting|turnover intention|job insecurity)\b'),
    ('餐旅領導力與組織支持', 'Leadership & Org. Support', '組織與人資', r'\b(leadership|transformational leader|servant leader|abusive supervision|organizational support|work engagement|psychological safety|job crafting)\b'),
    ('資源保存與社會交換理論', 'COR & Social Exchange', '組織與人資', r'\b(conservation of resources|social exchange theory|self-determination theory|job demands-resources|jd-r|signaling theory)\b'),
    ('服務失誤與補救體驗', 'Service Failure & Recovery', '消費與體驗', r'\b(service failure|service recovery|customer complaint|uncivil|misbehavior|dysfunctional customer|service sabotage)\b'),
    ('價值共創與顧客體驗', 'Value Co-Creation & Exp.', '消費與體驗', r'\b(value co-creation|co-creation|customer engagement|customer experience|tourist experience|memorable tourism|service-dominant)\b'),
    ('奢華旅宿與品牌忠誠', 'Luxury Hotels & Loyalty', '消費與體驗', r'\b(luxury hotel|luxury dining|michelin|brand loyalty|brand equity|willingness to pay|status consumption)\b'),
    ('身心療癒與健康福祉', 'Wellness & Well-being', '福祉與韌性', r'\b(well-being|wellbeing|wellness|healing|mindfulness|mental health|restorative|quality of life|happiness|life satisfaction)\b'),
    ('銀髮・獨旅與無障礙旅遊', 'Senior, Solo & Accessible', '福祉與韌性', r'\b(solo travel|senior touris|elderly|aging|accessible tourism|disabilit|inclusive tourism|female travel|women travel)\b'),
    ('危機韌性與地緣風險', 'Crisis Resilience & Risk', '福祉與韌性', r'\b(resilience|crisis management|covid-19|pandemic|geopolitic|disaster|risk perception|safety|terrorism|shock)\b'),
    ('需求預測與計量經濟', 'Demand Forecasting & Econ.', '經濟與財金', r'\b(demand forecasting|tourism demand|tourism economics|economic growth|multiplier|macroeconomic|exchange rate|inbound tourism)\b'),
    ('餐旅財金與收益定價', 'Finance, RevPAR & Pricing', '經濟與財金', r'\b(revpar|dynamic pricing|revenue management|financial performance|firm value|stock|reits?|capital|hotel performance|profitability|occupancy)\b'),
    ('政策衝擊與因果識別', 'Policy Shock & Causal ID', '經濟與財金', r'\b(difference-in-differences|\bdid\b|quasi-experiment|natural experiment|causal|policy|visa|tax|subsidy|regulation|synthetic control)\b'),
]

SEC_TRACKS = [
    ('S01', r'\b(compustat|crsp|wrds|refinitiv|lseg|tej|csmar|10-k|reits?|stock return|firm value|market value|financial performance|esg rating|esg committee|esg performance|greenwashing|board independence|ceo|corporate governance|credit risk|cost of capital|event study|listed hospitality|listed tourism|earnings)\b'),
    ('S02', r'\b(airbnb|inside airbnb|tripadvisor|yelp|expedia|booking\.com|google maps|online review|peer-to-peer accommodation|short-term rental|home-sharing|online travel agenc|ota\b|otas\b|cancellation|rebook|superhost|rating)\b'),
    ('S03', r'\b(unwto|un tourism|oecd|world bank|eurostat|google trends|visa-free|visa policy|emissions trading|ets\b|world heritage|mega-sport|olympic|anti-corruption|high-speed rail|tourism tax|macroeconomic|inbound tourism|double machine learning|synthetic control|city-level|provincial|country-level|government attention|housing wealth|mortgage)\b'),
    ('S04', r'\b(noaa|era5|em-dat|pm2\.5|wildfire|smoke|extreme weather|heatwave|natural disaster|geopolitic|terrorism|war\b|conflict|opensky|aviation big data|ais\b|automatic identification system|flight data|carbon efficiency|carbon footprint|antarctic|cruise emission)\b'),
    ('S05', r'\b(instagram|youtube|reddit|tiktok|douyin|xiaohongshu|weibo|lexisnexis|gdelt|multimodal|short-?form video|short video|photo curation|irony detection|media framing|digital discourse|user-generated content|\bugc\b|social media video)\b'),
    ('S06', r'\b(ebird|national park|openstreetmap|viirs|nighttime light|glassdoor|indeed|linkedin|job posting|employee review|uspto|patent|crowdsourced|protected area|congestion pricing|yellowstone|noctourism)\b'),
]

MICRO_COMPILED = [(zh, en, cl, re.compile(pat, re.I)) for zh, en, cl, pat in MICRO_CONCEPTS]
SEC_COMPILED = [(sid, re.compile(pat, re.I)) for sid, pat in SEC_TRACKS]


def configure_cjk_font():
    available = {f.name for f in font_manager.fontManager.ttflist}
    preferred = [
        'Microsoft JhengHei', 'Noto Sans CJK TC', 'Noto Sans TC',
        'WenQuanYi Zen Hei', 'WenQuanYi Micro Hei', 'PingFang TC', 'SimHei', 'DejaVu Sans'
    ]
    chosen = [f for f in preferred if f in available]
    if not chosen:
        chosen = ['DejaVu Sans']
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
    s = re.sub(r'\s+', ' ', s).strip()
    return s


def reconstruct_openalex_abstract(inv_idx):
    if not isinstance(inv_idx, dict) or not inv_idx:
        return ''
    positions = {}
    for word, idxs in inv_idx.items():
        for i in idxs:
            positions[i] = word
    if not positions:
        return ''
    return ' '.join(positions[i] for i in sorted(positions.keys())).strip()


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


def classify_new_article(title, keywords, abstract):
    blob = f"{title} ; {keywords} ; {abstract}"
    # Primary domain (highest regex match count; title weighted 2x)
    best_dom = 'Other / General Tourism & Hospitality'
    best_score = 0
    for dom_en, pat in DOMAIN_RULES:
        score = len(pat.findall(title)) * 2 + len(pat.findall(blob))
        if score > best_score:
            best_score = score
            best_dom = dom_en

    f_tags = [name for name, pat in FRONTIER_RULES if pat.search(blob)]
    has_full_abs = len(abstract.strip()) >= 80 and not abstract.strip().startswith('(受出版社')
    m_tags = [name for name, pat in METHOD_RULES if pat.search(blob)] if has_full_abs else []
    return best_dom, DOMAIN_META[best_dom]['zh'], '; '.join(f_tags) if f_tags else None, '; '.join(m_tags) if m_tags else None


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
    print(f"[Load] Loaded {len(records)} existing papers.")
    return headers, records


def fetch_new_papers(existing_dois, lookback_days=90):
    cutoff = (datetime.datetime.now(TAIPEI_TZ) - datetime.timedelta(days=lookback_days)).strftime('%Y-%m-%d')
    print(f"[Fetch] Querying Crossref since {cutoff} (lookback={lookback_days}d) across 7 journals...")
    new_rows = []
    added_by_journal = Counter()

    for js in JOURNAL_SPECS:
        jcode, tier, issn = js['code'], js['tier'], js['issn']
        cursor = '*'
        fetched_j = 0
        pages = 0
        while pages < 6:
            pages += 1
            q = urllib.parse.urlencode({
                'filter': f'from-pub-date:{cutoff},type:journal-article',
                'rows': '100',
                'cursor': cursor,
                'select': 'DOI,title,author,published-print,published-online,issued,volume,issue,abstract,subject',
            })
            url = f'https://api.crossref.org/journals/{issn}/works?{q}'
            payload = http_get_json(url)
            if not payload or 'message' not in payload:
                break
            msg = payload['message']
            items = msg.get('items', [])
            if not items:
                break

            for item in items:
                doi = str(item.get('DOI') or '').strip()
                if not doi:
                    continue
                doi_l = doi.lower()
                if doi_l in existing_dois:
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
                    nm = ' '.join(x for x in [a.get('given', ''), a.get('family', '')] if x).strip()
                    if not nm and a.get('name'):
                        nm = str(a['name']).strip()
                    if nm:
                        authors_list.append(nm)
                authors = '; '.join(authors_list)

                vol = item.get('volume')
                iss = item.get('issue')
                abstract = strip_jats(item.get('abstract'))
                subjects = [s.strip() for s in (item.get('subject') or []) if s and s.strip()]

                # Enrich via OpenAlex for missing abstract and keywords/topics
                oa_url = f'https://api.openalex.org/works/https://doi.org/{urllib.parse.quote(doi, safe="")}'
                oa = http_get_json(oa_url, timeout=15, retries=2)
                kw_list = []
                if oa:
                    if not abstract and oa.get('abstract_inverted_index'):
                        abstract = reconstruct_openalex_abstract(oa['abstract_inverted_index'])
                    for k in (oa.get('keywords') or []):
                        dn = k.get('display_name')
                        if dn:
                            kw_list.append(dn)
                    for t in (oa.get('topics') or [])[:5]:
                        dn = t.get('display_name')
                        if dn and dn not in kw_list:
                            kw_list.append(dn)
                if not kw_list:
                    kw_list = subjects[:6]
                keywords = '; '.join(kw_list)
                if not abstract:
                    abstract = '(受出版社非開放取用限制，詳見 DOI 連結與左側關鍵詞/主題)'

                dom_en, dom_zh, ftags, mtags = classify_new_article(title, keywords, abstract)
                new_rows.append([
                    jcode, tier, str(yr), pub_date, vol, iss,
                    title, authors, dom_en, dom_zh, ftags, mtags, keywords, doi, abstract
                ])
                existing_dois.add(doi_l)
                added_by_journal[jcode] += 1
                fetched_j += 1
                time.sleep(0.12)  # polite OpenAlex rate limit

            next_cursor = msg.get('next-cursor')
            if not next_cursor or next_cursor == cursor or len(items) < 100:
                break
            cursor = next_cursor

        print(f"  {jcode:6s} (ISSN {issn}): +{fetched_j} new articles")

    return new_rows, dict(added_by_journal)


def save_canonical_excel(headers, records, sync_history):
    wb = openpyxl.Workbook()
    # 1) 統計總覽 sheet
    ws_sum = wb.active
    ws_sum.title = '統計總覽'
    n_total = len(records)
    years = sorted({str(r[2]) for r in records if r[2]})
    yr_span = f"{years[0]}–{years[-1]}" if len(years) > 1 else years[0]
    full_abs_n = sum(1 for r in records if r[14] and len(str(r[14]).strip()) >= 80 and not str(r[14]).strip().startswith('(受出版社'))

    ws_sum['A1'] = f"{yr_span} 國際七大觀光餐旅 SSCI 期刊（TM, JTR, ATR, IJHM, IJCHM ＋ JST, JHMM）統計總覽（N = {n_total:,}）"
    ws_sum['A1'].font = Font(name='Microsoft JhengHei', size=13, bold=True, color='0F172A')
    ws_sum['A2'] = f"資料來源：Crossref + OpenAlex（完整摘要 {full_abs_n:,} 篇；每月月底自動同步更新）"
    ws_sum['A2'].font = Font(name='Microsoft JhengHei', size=10, color='475569')

    ws_sum['A4'] = '一、十大主研究領域 × 七本期刊分布（動態公式連結「全部論文」）'
    ws_sum['A4'].font = Font(name='Microsoft JhengHei', size=11, bold=True)
    sum_hdr = ['主研究領域（中文）', 'Primary Domain (EN)', '七刊總計', '七刊佔比', '核心五大', 'TM', 'JTR', 'ATR', 'IJHM', 'IJCHM', 'JST', 'JHMM']
    ws_sum.append([])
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
        ws_sum.cell(rnum, 5, f'=SUM(F{rnum}:J{rnum})')
        for ji, jcode in enumerate(JOURNAL_ORDER):
            ws_sum.cell(rnum, 6 + ji, f'=COUNTIFS(全部論文!$I$2:$I${last_row}, B{rnum}, 全部論文!$A$2:$A${last_row}, "{jcode}")')

    ws_sum.cell(tot_row, 1, '總計').font = Font(bold=True)
    ws_sum.cell(tot_row, 3, f'=SUM(C6:C{tot_row-1})').font = Font(bold=True)
    ws_sum.cell(tot_row, 4, f'=SUM(D6:D{tot_row-1})').number_format = '0.0%'
    for col_i in range(5, 13):
        col_let = openpyxl.utils.get_column_letter(col_i)
        ws_sum.cell(tot_row, col_i, f'=SUM({col_let}6:{col_let}{tot_row-1})').font = Font(bold=True)

    # 2) 全部論文 sheet (sorted by publication date desc)
    ws_all = wb.create_sheet('全部論文')
    ws_all.append(headers)
    for ci in range(1, len(headers) + 1):
        c = ws_all.cell(1, ci)
        c.font = Font(name='Microsoft JhengHei', bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor='1E293B')
    for r in records:
        ws_all.append(r)

    # 3) Curated subset sheets
    for sname, pred in [
        ('AI與機器人精選', lambda r: r[10] and 'AI / Generative AI / LLM & Service Robots' in str(r[10])),
        ('永續與氣候精選', lambda r: r[10] and 'Sustainability, Climate, Carbon & Food Waste' in str(r[10])),
        ('觀光經濟與餐旅財務', lambda r: r[8] == 'Tourism Economics, Forecasting, Revenue & Finance'),
    ]:
        ws_sub = wb.create_sheet(sname)
        ws_sub.append(headers)
        for r in records:
            if pred(r):
                ws_sub.append(r)

    # 4) 每月自動同步紀錄 sheet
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


def compute_mds_coords(items, vecs):
    X = np.array(vecs, dtype=float)
    norms = np.linalg.norm(X, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    Xn = X / norms
    sim = np.clip(Xn @ Xn.T, -1.0, 1.0)
    D = np.sqrt(np.maximum(0.0, 1.0 - sim))
    n = len(items)
    H = np.eye(n) - np.ones((n, n)) / n
    B = -0.5 * H @ (D ** 2) @ H
    eigvals, eigvecs = np.linalg.eigh(B)
    idx_sort = np.argsort(eigvals)[::-1]
    pos_eigs = np.maximum(eigvals[idx_sort], 0.0)
    total_pos = float(np.sum(pos_eigs)) or 1.0
    var_ratios = [round(float(pos_eigs[0] / total_pos * 100), 1), round(float(pos_eigs[1] / total_pos * 100), 1)]
    top2 = np.maximum(eigvals[idx_sort[:2]], 1e-6)
    coords = eigvecs[:, idx_sort[:2]] * np.sqrt(top2)
    for axis in range(2):
        mx = np.max(np.abs(coords[:, axis])) or 1.0
        coords[:, axis] /= mx
    return coords, var_ratios


def build_analytics_payload(records, sync_meta):
    N = len(records)
    years_all = sorted({int(str(r[2])) for r in records if r[2] and str(r[2]).isdigit()})
    # Balanced-4 comparison always uses the latest year where ALL 4 Balanced-4 journals have >= 50 papers
    b4_yr_j_counts = Counter((int(str(r[2])), r[0]) for r in records if r[0] in BALANCED_4 and r[2] and str(r[2]).isdigit())
    eligible_b4_years = [y for y in years_all if y > 2025 and all(b4_yr_j_counts[(y, j)] >= 50 for j in BALANCED_4)]
    b4_y_start = 2025
    b4_y_end = max(eligible_b4_years) if eligible_b4_years else 2026

    domain_counts = Counter()
    domain_b4_s = Counter()
    domain_b4_e = Counter()
    frontier_counts = Counter()
    frontier_b4_s = Counter()
    frontier_b4_e = Counter()
    method_counts = Counter()
    dom_front = Counter()
    front_front = Counter()
    dom_method = Counter()
    front_method = Counter()
    jour_dom = Counter()
    micro_counts = Counter()
    micro_cooc = Counter()
    micro_b4_s = Counter()
    micro_b4_e = Counter()

    b4_total_s = 0
    b4_total_e = 0
    full_abs_count = 0
    with_method_count = 0
    multi_frontier_hist = Counter()
    cross_domain_papers = 0

    mc_zh_to_id = {zh: f'MC{i+1:02d}' for i, (zh, _, _, _) in enumerate(MICRO_CONCEPTS)}
    papers_slim = []

    for r in records:
        j, tier, yr, dt, vol, iss, title, auth, dom_en, dom_zh, ftags, mtags, kw, doi, abst = r
        if dom_en not in DOMAIN_META:
            dom_en = 'Other / General Tourism & Hospitality'
        did = DOMAIN_META[dom_en]['id']
        yr_i = int(str(yr)) if yr and str(yr).isdigit() else 2026
        is_b4 = j in BALANCED_4
        if is_b4:
            if yr_i == b4_y_start: b4_total_s += 1
            elif yr_i == b4_y_end: b4_total_e += 1

        f_list = [t.strip() for t in str(ftags).split(';') if t.strip() in FRONTIER_META] if ftags else []
        m_list = [t.strip() for t in str(mtags).split(';') if t.strip() in METHOD_META] if mtags else []
        f_ids = [FRONTIER_META[x]['id'] for x in f_list]
        m_ids = [METHOD_META[x]['id'] for x in m_list]

        abst_raw = str(abst or '').strip()
        has_full_abs = (len(abst_raw) >= 80) and (not abst_raw.startswith('(受出版社'))
        if has_full_abs: full_abs_count += 1
        if m_ids: with_method_count += 1

        domain_counts[dom_en] += 1
        jour_dom[(j, dom_en)] += 1
        if is_b4:
            if yr_i == b4_y_start: domain_b4_s[dom_en] += 1
            elif yr_i == b4_y_end: domain_b4_e[dom_en] += 1

        multi_frontier_hist[len(f_ids)] += 1
        if any((did, fid) not in NATIVE_PAIRS for fid in f_ids):
            cross_domain_papers += 1

        for f in f_list:
            frontier_counts[f] += 1
            dom_front[(dom_en, f)] += 1
            if is_b4:
                if yr_i == b4_y_start: frontier_b4_s[f] += 1
                elif yr_i == b4_y_end: frontier_b4_e[f] += 1
        for a, b in combinations(sorted(set(f_list)), 2):
            front_front[(a, b)] += 1

        for m in m_list:
            method_counts[m] += 1
            dom_method[(dom_en, m)] += 1
            for f in f_list:
                front_method[(f, m)] += 1

        abst_clean = abst_raw if has_full_abs else ''
        text_blob = f"{title or ''} ; {kw or ''} ; {abst_clean}"
        mc_hits = []
        for zh, en, cl, pat in MICRO_COMPILED:
            if pat.search(text_blob):
                mc_hits.append(zh)
                micro_counts[zh] += 1
                if is_b4:
                    if yr_i == b4_y_start: micro_b4_s[zh] += 1
                    elif yr_i == b4_y_end: micro_b4_e[zh] += 1
        for a, b in combinations(sorted(set(mc_hits)), 2):
            micro_cooc[(a, b)] += 1

        sec_hits = [sid for sid, pat in SEC_COMPILED if pat.search(text_blob)]

        papers_slim.append({
            'j': j,
            't': 1 if tier == '核心五大' else 2,
            'y': yr_i,
            'ti': str(title or '').strip(),
            'au': str(auth or '').strip(),
            'd': did,
            'f': f_ids,
            'm': m_ids,
            'abs': 1 if has_full_abs else 0,
            'mc': [mc_zh_to_id[x] for x in mc_hits],
            'sec': sec_hits,
            'doi': str(doi or '').strip(),
        })

    # Compute Classical MDS for 28 micro-concepts
    mc_names = [x[0] for x in MICRO_CONCEPTS]
    mc_n = len(mc_names)
    mc_mat = np.zeros((mc_n, mc_n))
    for i, a in enumerate(mc_names):
        mc_mat[i, i] = 1.0
        for j, b in enumerate(mc_names):
            if i == j: continue
            c = micro_cooc.get((min(a, b), max(a, b)), 0)
            denom = math.sqrt((micro_counts[a] or 1) * (micro_counts[b] or 1))
            mc_mat[i, j] = c / denom
    mc_coords, mc_var = compute_mds_coords(mc_names, mc_mat)

    b4_s_den = b4_total_s or 1
    b4_e_den = b4_total_e or 1

    front_list = list(FRONTIER_META.keys())
    meth_list = list(METHOD_META.keys())

    ff_links = []
    for i, a in enumerate(front_list):
        for j, b in enumerate(front_list):
            if j <= i: continue
            c = front_front.get((min(a, b), max(a, b)), 0)
            exp = frontier_counts[a] * frontier_counts[b] / N
            ff_links.append({
                's': FRONTIER_META[a]['id'], 't': FRONTIER_META[b]['id'],
                'c': c, 'lift': round(c / exp, 2) if exp > 0 else 0, 'exp': round(exp, 1)
            })

    df_matrix = []
    for dom_en in DOMAIN_META.keys():
        did = DOMAIN_META[dom_en]['id']
        for f in front_list:
            fid = FRONTIER_META[f]['id']
            c = dom_front[(dom_en, f)]
            df_matrix.append({
                'd': did, 'f': fid, 'c': c,
                'pct_d': round(c / domain_counts[dom_en] * 100, 1) if domain_counts[dom_en] else 0,
                'native': ((did, fid) in NATIVE_PAIRS)
            })

    summary = {
        'N': N,
        'years': years_all,
        'b4_start_year': b4_y_start,
        'b4_end_year': b4_y_end,
        'b4_start_n': b4_total_s,
        'b4_end_n': b4_total_e,
        'full_abs': full_abs_count,
        'with_method': with_method_count,
        'method_mentions': sum(method_counts.values()),
        'with_frontier': N - multi_frontier_hist[0],
        'multi_frontier': N - multi_frontier_hist[0] - multi_frontier_hist[1],
        'cross_domain': cross_domain_papers,
        'cross_domain_pct': round(cross_domain_papers / N * 100, 1),
        'multi_hist': {str(k): v for k, v in sorted(multi_frontier_hist.items())},
        'mds_var': mc_var,
        'sync': sync_meta,
    }

    meta = {
        'summary': summary,
        'journals': [
            {
                'id': js['code'], 'tier': js['tier'], 'b4': js['b4'], 'name': js['name'],
                'total': sum(1 for p in papers_slim if p['j'] == js['code']),
            } for js in JOURNAL_SPECS
        ],
        'domains': [
            {
                'id': DOMAIN_META[d]['id'], 'en': d, 'zh': DOMAIN_META[d]['zh'],
                'short': DOMAIN_META[d]['short'], 'color': DOMAIN_META[d]['color'],
                'total': domain_counts[d], 'pct': round(domain_counts[d] / N * 100, 1),
                'b4_delta': round((domain_b4_e[d] / b4_e_den - domain_b4_s[d] / b4_s_den) * 100, 1),
            } for d in DOMAIN_META.keys()
        ],
        'frontiers': [
            {
                'id': FRONTIER_META[f]['id'], 'en': f, 'short': FRONTIER_META[f]['short'],
                'mini': FRONTIER_META[f]['mini'], 'color': FRONTIER_META[f]['color'],
                'total': frontier_counts[f], 'pct': round(frontier_counts[f] / N * 100, 1),
                'b4_delta': round((frontier_b4_e[f] / b4_e_den - frontier_b4_s[f] / b4_s_den) * 100, 1),
            } for f in front_list
        ],
        'methods': [
            {
                'id': METHOD_META[m]['id'], 'en': m, 'short': METHOD_META[m]['short'],
                'color': METHOD_META[m]['color'], 'total': method_counts[m],
            } for m in meth_list
        ],
        'micro_concepts': [
            {
                'id': f'MC{i+1:02d}', 'zh': zh, 'en': en, 'cluster': cl,
                'total': micro_counts[zh], 'pct': round(micro_counts[zh] / N * 100, 1),
                'b4_delta': round((micro_b4_e[zh] / b4_e_den - micro_b4_s[zh] / b4_s_den) * 100, 1),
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
            for (a, b), c in micro_cooc.items() if c >= 10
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
    fig = plt.figure(figsize=(21, 12.4), dpi=220, facecolor='#f8fafc')
    fig.text(0.025, 0.962, f"{yr_span} 國際七大觀光餐旅頂刊（N = {N:,}）學術研究概念分配與跨領域結合圖譜",
             fontsize=20, fontweight='bold', color='#0f172a')
    fig.text(0.025, 0.935,
             f"核心五大（TM・JTR・ATR・IJHM・IJCHM）＋延伸二刊（JST・JHMM）｜{summary['with_frontier']/N*100:.1f}% 具前沿標籤、{summary['cross_domain_pct']}% 跨領域非原生結合（{summary['cross_domain']:,} 篇）、{summary['multi_frontier']/N*100:.1f}% 多前沿融合｜更新：{summary['sync']['last_updated_date']}",
             fontsize=10.6, color='#475569')

    ax1 = fig.add_axes([0.02, 0.045, 0.54, 0.86], facecolor='#ffffff')
    ax1.set_xlim(-1.42, 1.42); ax1.set_ylim(-1.42, 1.42); ax1.axis('off')
    ax1.add_patch(FancyBboxPatch((-1.40, -1.40), 2.80, 2.80, boxstyle='round,pad=0.02,rounding_size=0.05',
                                 facecolor='#ffffff', edgecolor='#e2e8f0', linewidth=1.4, zorder=0))
    ax1.text(-1.33, 1.305, 'A. 核心概念分配與跨領域結合網絡（內環：八大前沿概念共現 ｜ 外環：十大主研究領域跨界連結）',
             fontsize=12.2, fontweight='bold', color='#0f172a', zorder=10)
    ax1.text(-1.33, 1.225, '節點面積＝論文篇數 ｜ 內環連線粗細＝前沿概念兩兩共現篇數（標註前 10 強） ｜ 外環虛線＝主領域向非原生前沿跨界結合（25 篇以上）',
             fontsize=9.0, color='#64748b', zorder=10)

    cy, R_IN, R_OUT = -0.02, 0.50, 0.96
    ax1.add_patch(Circle((0, cy), R_IN, fill=False, edgecolor='#e2e8f0', linestyle='--', linewidth=1.0, zorder=1))
    ax1.add_patch(Circle((0, cy), R_OUT, fill=False, edgecolor='#f1f5f9', linestyle='-', linewidth=1.6, zorder=1))

    f_order = ['F01', 'F05', 'F04', 'F06', 'F02', 'F03', 'F07', 'F08']
    d_order = ['D01', 'D06', 'D07', 'D04', 'D02', 'D08', 'D03', 'D10', 'D09', 'D05']
    f_pos = {fid: (R_IN * math.cos(math.radians(112.5 - i * 45)), cy + R_IN * math.sin(math.radians(112.5 - i * 45))) for i, fid in enumerate(f_order)}
    d_pos = {did: (R_OUT * math.cos(math.radians(108 - i * 36)), cy + R_OUT * math.sin(math.radians(108 - i * 36))) for i, did in enumerate(d_order)}

    for item in df_matrix:
        if item['d'] == 'D11' or item['native'] or item['c'] < 25: continue
        x1, y1 = d_pos[item['d']]; x2, y2 = f_pos[item['f']]
        ax1.add_patch(FancyArrowPatch((x1, y1), (x2, y2), connectionstyle='arc3,rad=0.14', arrowstyle='-',
                                      linewidth=0.8 + (item['c'] - 25) / 28.0, linestyle=(0, (4, 2.5)),
                                      color=dom_by_id[item['d']]['color'], alpha=min(0.55, 0.22 + item['c'] / 180.0), zorder=2))

    sorted_ff = sorted(ff_links, key=lambda x: x['c'], reverse=True)
    max_ff = max([x['c'] for x in sorted_ff] + [1])
    top10_pairs = {(x['s'], x['t']) for x in sorted_ff[:10]}
    for link in sorted_ff:
        c = link['c']
        if c < 10: continue
        x1, y1 = f_pos[link['s']]; x2, y2 = f_pos[link['t']]
        lw = 0.7 + (c / max_ff) * 6.2
        ecol, alpha = ('#1d4ed8', 0.78) if c >= max(45, max_ff * 0.5) else (('#0f766e', 0.56) if c >= 30 else ('#94a3b8', 0.30))
        ctrl_x, ctrl_y = ((x1 + x2) / 2) * 0.50, cy + (((y1 + y2) / 2) - cy) * 0.50
        t = np.linspace(0, 1, 50)
        ax1.plot((1-t)**2*x1 + 2*(1-t)*t*ctrl_x + t**2*x2, (1-t)**2*y1 + 2*(1-t)*t*ctrl_y + t**2*y2,
                 color=ecol, linewidth=lw, alpha=alpha, solid_capstyle='round', zorder=3)
        if (link['s'], link['t']) in top10_pairs:
            pt = 0.34 if link in sorted_ff[3:5] else 0.42
            lx = (1-pt)**2*x1 + 2*(1-pt)*pt*ctrl_x + pt**2*x2
            ly = (1-pt)**2*y1 + 2*(1-pt)*pt*ctrl_y + pt**2*y2
            ax1.text(lx, ly, f"{c}", fontsize=8.1, fontweight='bold', color='#0f172a', ha='center', va='center', zorder=7,
                     bbox=dict(boxstyle='round,pad=0.17', facecolor='#eff6ff', edgecolor=ecol, linewidth=0.9))

    max_f = max([f['total'] for f in frontiers] + [1])
    for fid in f_order:
        f = front_by_id[fid]; x, y = f_pos[fid]
        r = 0.064 + math.sqrt(f['total'] / max_f) * 0.082
        ax1.add_patch(Circle((x, y), r, facecolor=f['color'], edgecolor='#ffffff', linewidth=2.5, alpha=0.96, zorder=8))
        ax1.add_patch(Circle((x, y), r + 0.011, fill=False, edgecolor=f['color'], linewidth=1.1, alpha=0.35, zorder=7))
        ax1.text(x, y + 0.020, f['mini'], fontsize=8.3, fontweight='bold', color='#ffffff', ha='center', va='center', zorder=9)
        ax1.text(x, y - 0.034, f"{f['total']}篇 ({f['pct']}%)", fontsize=7.3, color='#f8fafc', ha='center', va='center', zorder=9)

    max_d = max([d['total'] for d in domains] + [1])
    for did in d_order:
        d = dom_by_id[did]; x, y = d_pos[did]
        r = 0.062 + math.sqrt(d['total'] / max_d) * 0.060
        ax1.add_patch(Circle((x, y), r, facecolor='#ffffff', edgecolor=d['color'], linewidth=3.2, zorder=8))
        ax1.add_patch(Circle((x, y), r * 0.86, facecolor=d['color'], alpha=0.14, edgecolor='none', zorder=8))
        d_col = '#059669' if d['b4_delta'] > 0 else ('#dc2626' if d['b4_delta'] < -0.5 else '#64748b')
        ax1.text(x, y + 0.024, d['short'], fontsize=8.3, fontweight='bold', color='#0f172a', ha='center', va='center', zorder=9)
        ax1.text(x, y - 0.024, f"{d['total']}篇", fontsize=7.9, fontweight='bold', color=d['color'], ha='center', va='center', zorder=9)
        ang = math.atan2(y - cy, x)
        ax1.text(x + (r + 0.088)*math.cos(ang), y + (r + 0.072)*math.sin(ang), f"B4 {d['b4_delta']:+.1f}pp",
                 fontsize=7.2, fontweight='bold', color=d_col, ha='center', va='center', zorder=9,
                 bbox=dict(boxstyle='round,pad=0.15', facecolor='#f8fafc', edgecolor=d_col, linewidth=0.75, alpha=0.96))

    ax1.text(0, cy, f"N = {N:,}\n多前沿融合\n{summary['multi_frontier']:,} 篇 ({summary['multi_frontier']/N*100:.1f}%)",
             fontsize=8.3, fontweight='bold', color='#334155', ha='center', va='center', zorder=9,
             bbox=dict(boxstyle='round,pad=0.30', facecolor='#f8fafc', edgecolor='#cbd5e1', linewidth=1.1, alpha=0.94))

    ax1.legend(handles=[
        Line2D([0], [0], color='#1d4ed8', lw=4.0, label='強前沿共現'),
        Line2D([0], [0], color='#0f766e', lw=2.5, label='中前沿共現'),
        Line2D([0], [0], color='#64748b', lw=1.6, linestyle='--', label='領域非原生跨界 (25篇以上)'),
        Line2D([0], [0], marker='o', color='w', markerfacecolor='#2563eb', markersize=9, label='內環：八大前沿概念'),
        Line2D([0], [0], marker='o', color='w', markerfacecolor='#fff', markeredgecolor='#10b981', markeredgewidth=2.2, markersize=9, label='外環：十大主領域 (附B4消長)'),
    ], loc='lower center', bbox_to_anchor=(0.5, 0.008), ncol=3, frameon=True, facecolor='#f8fafc', edgecolor='#e2e8f0', fontsize=8.1)

    # Panel B: 28 Micro-concepts MDS
    ax2 = fig.add_axes([0.585, 0.385, 0.395, 0.52], facecolor='#ffffff')
    for sp in ['top', 'right']: ax2.spines[sp].set_visible(False)
    for sp in ['bottom', 'left']: ax2.spines[sp].set_color('#cbd5e1')
    cluster_colors = {'科技與數位':'#2563eb','永續與環境':'#059669','目的地與治理':'#0d9488','行銷與平台':'#ea580c','組織與人資':'#db2777','消費與體驗':'#d97706','福祉與韌性':'#dc2626','經濟與財金':'#0284c7'}
    mc_by_id = {m['id']: m for m in micros}
    for lk in micro_links:
        if lk['c'] < 15: continue
        a, b = mc_by_id[lk['s']], mc_by_id[lk['t']]
        ax2.plot([a['x'], b['x']], [a['y'], b['y']], color='#94a3b8', linewidth=0.6 + (lk['c'] - 14) / 14.0, alpha=0.35, zorder=1)
    for m in micros:
        ax2.scatter(m['x'], m['y'], s=55 + m['total'] * 1.5, color=cluster_colors[m['cluster']], alpha=0.84, edgecolors='#ffffff', linewidths=1.5, zorder=4)

    n_mc = len(micros)
    lx = np.array([m['x'] for m in micros], dtype=float)
    ly = np.array([m['y'] + 0.085 for m in micros], dtype=float)
    ox = np.array([m['x'] for m in micros], dtype=float)
    oy = np.array([m['y'] for m in micros], dtype=float)
    lw_box = np.array([0.045 * (len(m['zh']) + 3.2) for m in micros], dtype=float)
    lh_box = np.full(n_mc, 0.118)
    for _ in range(260):
        fx = np.zeros(n_mc); fy = np.zeros(n_mc)
        for i in range(n_mc):
            for j in range(i + 1, n_mc):
                dx, dy = lx[i] - lx[j], ly[i] - ly[j]
                mx, my = (lw_box[i] + lw_box[j]) * 0.52, (lh_box[i] + lh_box[j]) * 0.56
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
                     fontsize=7.2, fontweight='bold' if m['total'] >= 90 else 'normal', color='#0f172a', ha='center', va='center', zorder=6,
                     arrowprops=dict(arrowstyle='-', color='#94a3b8', lw=0.65, alpha=0.75) if dist > 0.09 else None,
                     bbox=dict(boxstyle='round,pad=0.12', facecolor='#ffffff', edgecolor='#e2e8f0', linewidth=0.45, alpha=0.88))
    ax2.axhline(0, color='#e2e8f0', linestyle=':', lw=1.0, zorder=0); ax2.axvline(0, color='#e2e8f0', linestyle=':', lw=1.0, zorder=0)
    ax2.set_xlim(-1.32, 1.32); ax2.set_ylim(-1.24, 1.26); ax2.set_xticks([]); ax2.set_yticks([])
    ax2.set_title('B. 28 大微觀學術概念二維空間分布（全語料 Classical MDS 共現距離）', fontsize=11.5, fontweight='bold', color='#0f172a', loc='left', pad=10)
    ax2.set_xlabel(f"MDS 維度 1（餘弦距離主軸投影，解釋變異 {summary['mds_var'][0]}%；軸向無固定左右語意）", fontsize=8.3, color='#475569')
    ax2.set_ylabel(f"MDS 維度 2（解釋變異 {summary['mds_var'][1]}%；2D 合計 {summary['mds_var'][0]+summary['mds_var'][1]:.1f}%）", fontsize=8.3, color='#475569')
    ax2.legend(handles=[Line2D([0],[0],marker='o',color='w',markerfacecolor=c,markersize=7,label=k) for k,c in cluster_colors.items()],
               loc='lower center', bbox_to_anchor=(0.5, -0.18), ncol=4, frameon=True, facecolor='#f8fafc', edgecolor='#e2e8f0', fontsize=7.5)

    # Panel C
    ax3 = fig.add_axes([0.585, 0.045, 0.395, 0.242], facecolor='#ffffff'); ax3.axis('off')
    ax3.add_patch(FancyBboxPatch((0,0),1,1,boxstyle='round,pad=0.01,rounding_size=0.03',facecolor='#ffffff',edgecolor='#e2e8f0',lw=1.2,transform=ax3.transAxes))
    ax3.text(0.03, 0.875, 'C. 概念結合深度結構與「高密度交匯 vs. 低密度藍海」摘要', fontsize=11.3, fontweight='bold', color='#0f172a', transform=ax3.transAxes)
    mh = summary['multi_hist']
    v0, v1, v2 = mh.get('0',0), mh.get('1',0), mh.get('2',0)
    v34 = sum(v for k, v in mh.items() if int(k) >= 3)
    left_x = 0.03
    for v, lb, col in zip([v0,v1,v2,v34], [f'無前沿\n{v0} ({v0/N*100:.1f}%)',f'單一前沿\n{v1} ({v1/N*100:.1f}%)',f'雙重融合\n{v2} ({v2/N*100:.1f}%)',f'3+重\n{v34}'], ['#94a3b8','#38bdf8','#2563eb','#7c3aed']):
        w = 0.94 * (v / N)
        ax3.add_patch(FancyBboxPatch((left_x, 0.635), max(w-0.004, 0.01), 0.16, boxstyle='round,pad=0,rounding_size=0.015', facecolor=col, edgecolor='#fff', lw=1.0, transform=ax3.transAxes))
        if w > 0.11: ax3.text(left_x+w/2, 0.715, lb, fontsize=7.5, fontweight='bold', color='#fff', ha='center', va='center', transform=ax3.transAxes)
        else: ax3.text(left_x+w/2, 0.825, f'3+重:{v34}篇', fontsize=7.2, fontweight='bold', color='#7c3aed', ha='center', va='bottom', transform=ax3.transAxes)
        left_x += w

    top6_lines = [f"{i+1}. {front_by_id[lk['s']]['mini']} × {front_by_id[lk['t']]['mini']}：{lk['c']} 篇 (Lift {lk['lift']:.2f}x)" for i, lk in enumerate(sorted_ff[:6])]
    ax3.add_patch(FancyBboxPatch((0.03,0.055),0.455,0.52,boxstyle='round,pad=0.01,rounding_size=0.02',facecolor='#eff6ff',edgecolor='#bfdbfe',lw=1.0,transform=ax3.transAxes))
    ax3.text(0.05, 0.495, '【紅海交匯】最密集雙前沿結合 TOP 6', fontsize=8.6, fontweight='bold', color='#1e3a8a', transform=ax3.transAxes)
    ax3.text(0.05, 0.425, '\n'.join(top6_lines), fontsize=7.5, color='#1e293b', va='top', linespacing=1.45, transform=ax3.transAxes)

    low5 = sorted([lk for lk in ff_links if lk['c'] > 0], key=lambda x: x['c'])[:4]
    low_lines = [f"• {front_by_id[lk['s']]['mini']} × {front_by_id[lk['t']]['mini']}：僅 {lk['c']} 篇" for lk in low5] + [
        f"• 每月月底自動抓取七刊新文並重算圖譜",
        f"• B4 基準：{summary['b4_start_year']}({summary['b4_start_n']}) vs {summary['b4_end_year']}({summary['b4_end_n']})"
    ]
    ax3.add_patch(FancyBboxPatch((0.515,0.055),0.455,0.52,boxstyle='round,pad=0.01,rounding_size=0.02',facecolor='#ecfdf5',edgecolor='#a7f3d0',lw=1.0,transform=ax3.transAxes))
    ax3.text(0.535, 0.495, '【低密度藍海】最少結合前沿組合與同步狀態', fontsize=8.5, fontweight='bold', color='#065f46', transform=ax3.transAxes)
    ax3.text(0.535, 0.425, '\n'.join(low_lines), fontsize=7.5, color='#1e293b', va='top', linespacing=1.45, transform=ax3.transAxes)

    fig.savefig(FIG1_OUT_PATH, dpi=220, facecolor='#f8fafc')
    plt.close(fig)

    # --- FIGURE 2 ---
    fig2, (axL, axR) = plt.subplots(1, 2, figsize=(20.5, 10.2), dpi=220, facecolor='#f8fafc', gridspec_kw={'width_ratios': [1.18, 1.0], 'wspace': 0.24})
    fig2.text(0.03, 0.955, f"{yr_span} 觀光餐旅十大主研究領域 × 前沿概念與實證方法「雙維結合矩陣」（N = {N:,}）", fontsize=18.0, fontweight='bold', color='#0f172a')
    fig2.text(0.03, 0.923, f"左圖：主領域 × 前沿概念滲透率（黑框為原生核心，含 D07×療癒/危機；共 {summary['cross_domain']:,} 篇 {summary['cross_domain_pct']}% 非原生跨界）；右圖：具方法標註 {summary['with_method']:,} 篇（完整摘要 {summary['full_abs']:,} 篇，總標籤 {summary['method_mentions']:,} 個）", fontsize=10.2, color='#475569')

    dom_ids = [d['id'] for d in domains]
    front_ids = [f['id'] for f in frontiers]
    meth_ids = [m['id'] for m in methods]
    df_lk = {(x['d'], x['f']): x for x in df_matrix}
    dm_lk = {(x['d'], x['m']): x['c'] for x in dm_matrix}

    mat_df_cnt = np.array([[df_lk[(d, f)]['c'] for f in front_ids] for d in dom_ids])
    mat_df_pct = np.array([[df_lk[(d, f)]['pct_d'] for f in front_ids] for d in dom_ids])
    mat_df_nat = np.array([[df_lk[(d, f)]['native'] for f in front_ids] for d in dom_ids])

    imL = axL.imshow(mat_df_pct, cmap='YlGnBu', aspect='auto', vmin=0, vmax=65)
    axL.set_xticks(range(len(front_ids))); axL.set_xticklabels([f"{f['mini']}\n({f['total']})" for f in frontiers], fontsize=8.9, fontweight='bold', color='#1e293b', rotation=22, ha='right')
    axL.set_yticks(range(len(dom_ids))); axL.set_yticklabels([f"{d['short']}\n(n={d['total']})" for d in domains], fontsize=9.3, fontweight='bold', color='#0f172a')
    axL.set_title('A. 十大主研究領域 × 八大前沿概念結合熱力圖（佔各領域 %）', fontsize=12.3, fontweight='bold', color='#0f172a', pad=14, loc='left')
    for i in range(len(dom_ids)):
        for j in range(len(front_ids)):
            cnt, pct = int(mat_df_cnt[i,j]), float(mat_df_pct[i,j])
            axL.text(j, i, '—' if cnt == 0 else f"{cnt}\n({pct:.0f}%)", ha='center', va='center', fontsize=8.1,
                     fontweight='bold' if (cnt >= 30 or mat_df_nat[i,j]) else 'normal', color='#cbd5e1' if cnt == 0 else ('#fff' if pct >= 34 else '#0f172a'))
            if mat_df_nat[i,j]: axL.add_patch(mpatches.Rectangle((j-0.48, i-0.48), 0.96, 0.96, fill=False, edgecolor='#0f172a', lw=2.2, zorder=5))
            elif cnt >= 30: axL.add_patch(mpatches.Rectangle((j-0.46, i-0.46), 0.92, 0.92, fill=False, edgecolor='#f59e0b', lw=1.8, linestyle='--', zorder=4))
    fig2.colorbar(imL, ax=axL, fraction=0.032, pad=0.02).set_label('領域內滲透率 (%)', fontsize=9, color='#475569')
    axL.text(0.0, -0.175, '[實黑框]＝該領域原生核心前沿概念   ｜   [橘虛框]＝跨領域高強度融合熱點（非原生且達 30 篇以上）', transform=axL.transAxes, fontsize=8.8, fontweight='bold', color='#334155')

    mat_dm_cnt = np.array([[dm_lk[(d, m)] for m in meth_ids] for d in dom_ids])
    row_sums = np.maximum(mat_dm_cnt.sum(axis=1, keepdims=True), 1)
    mat_dm_pct = mat_dm_cnt / row_sums * 100.0
    imR = axR.imshow(mat_dm_pct, cmap='OrRd', aspect='auto', vmin=0, vmax=45)
    axR.set_xticks(range(len(meth_ids))); axR.set_xticklabels([f"{m['short']}\n({m['total']})" for m in methods], fontsize=8.9, fontweight='bold', color='#1e293b', rotation=22, ha='right')
    axR.set_yticks(range(len(dom_ids))); axR.set_yticklabels([d['short'] for d in domains], fontsize=9.1, color='#334155')
    axR.set_title('B. 十大主研究領域 × 七大實證方法結合熱力圖（佔各領域方法總標籤 %）', fontsize=12.3, fontweight='bold', color='#0f172a', pad=14, loc='left')
    for i in range(len(dom_ids)):
        for j in range(len(meth_ids)):
            cnt, pct = int(mat_dm_cnt[i,j]), float(mat_dm_pct[i,j])
            axR.text(j, i, '0' if cnt == 0 else f"{cnt}\n({pct:.0f}%)", ha='center', va='center', fontsize=8.2,
                     fontweight='bold' if pct >= 20 else 'normal', color='#cbd5e1' if cnt == 0 else ('#fff' if pct >= 24 else '#0f172a'))
    fig2.colorbar(imR, ax=axR, fraction=0.036, pad=0.02).set_label('領域內方法佔比 (%)', fontsize=9, color='#475569')
    axR.text(0.0, -0.175, '★ 註：每格 % 分母為該領域方法總標籤數（單篇可複選）；未標註屬摘要受限或未明示，不代表未使用該方法', transform=axR.transAxes, fontsize=8.5, fontweight='bold', color='#9a3412')

    fig2.subplots_adjust(left=0.105, right=0.96, top=0.865, bottom=0.165)
    fig2.savefig(FIG2_OUT_PATH, dpi=220, facecolor='#f8fafc')
    plt.close(fig2)
    print(f"[Charts] Regenerated {FIG1_OUT_PATH.name} and {FIG2_OUT_PATH.name}")


def render_atlas_html(meta, papers_slim):
    # Preserve existing secondary roadmap from template JSON file
    sec_path = SCRIPT_DIR / 'secondary_roadmap.json'
    with open(sec_path, 'r', encoding='utf-8') as f:
        meta_for_html = {
            'summary': meta['summary'],
            'journals': meta['journals'],
            'domains': meta['domains'],
            'frontiers': meta['frontiers'],
            'methods': meta['methods'],
            'micro_concepts': meta['micro_concepts'],
            'secondary': json.load(f),
        }
    tmpl = ATLAS_TEMPLATE_PATH.read_text(encoding='utf-8')
    html = tmpl.replace('__EMBEDDED_META__', json.dumps(meta_for_html, ensure_ascii=False, separators=(',', ':')))
    html = html.replace('__EMBEDDED_PAPERS__', json.dumps(papers_slim, ensure_ascii=False, separators=(',', ':')))
    ATLAS_OUT_PATH.write_text(html, encoding='utf-8')
    print(f"[Atlas] Rebuilt {ATLAS_OUT_PATH.name} ({ATLAS_OUT_PATH.stat().st_size/1024:.1f} KB)")


def update_portal_counts(total_n, full_abs_n, yr_span, last_updated_date):
    if not PORTAL_INDEX_PATH.exists():
        return
    text = PORTAL_INDEX_PATH.read_text(encoding='utf-8')
    # Update dynamic markers in master-portal/index.html cleanly
    text_new = re.sub(r'七大 SSCI 頂刊 ‧ N=[0-9,]+', f'七大 SSCI 頂刊 ‧ N={total_n:,}', text)
    text_new = re.sub(r'觀光餐旅頂刊（N=[0-9,]+）', f'觀光餐旅頂刊（N={total_n:,}）', text_new)
    text_new = re.sub(r'共 [0-9,]+ 篇實證語料（完整摘要 [0-9,]+ 篇）', f'共 {total_n:,} 篇實證語料（完整摘要 {full_abs_n:,} 篇）', text_new)
    text_new = re.sub(r'下載論文總表 [0-9,]+ 篇 \(\.xlsx\)', f'下載最新論文總表 {total_n:,} 篇 (.xlsx)', text_new)
    text_new = re.sub(r'下載最新論文總表 [0-9,]+ 篇 \(\.xlsx\)', f'下載最新論文總表 {total_n:,} 篇 (.xlsx)', text_new)
    if text_new != text:
        PORTAL_INDEX_PATH.write_text(text_new, encoding='utf-8')
        print(f"[Portal] Updated paper counts in {PORTAL_INDEX_PATH.name} -> N={total_n:,} (updated {last_updated_date})")


def main():
    parser = argparse.ArgumentParser(description='Monthly update for Tourism & Hospitality Concept Atlas')
    parser.add_argument('--rebuild-only', action='store_true', help='Skip API crawl; rebuild outputs from existing Excel')
    parser.add_argument('--lookback-days', type=int, default=90, help='Days to look back on Crossref per journal')
    parser.add_argument('--mode', default='manual', help='Run mode label for update log')
    parser.add_argument('--check-month-end', action='store_true', help='Exit 0 without running unless today (Asia/Taipei) is last day of month')
    args = parser.parse_args()

    now_tp = datetime.datetime.now(TAIPEI_TZ)
    if args.check_month_end:
        tomorrow = now_tp + datetime.timedelta(days=1)
        if tomorrow.day != 1:
            print(f"[Guard] Today ({now_tp.strftime('%Y-%m-%d %H:%M %Z')}) is NOT the last day of the month. Skipping.")
            return
        print(f"[Guard] Confirmed last day of month ({now_tp.strftime('%Y-%m-%d %Z')}). Proceeding!")

    headers, records = load_existing_rows()
    existing_dois = {str(r[13] or '').strip().lower() for r in records if r[13]}

    added_rows = []
    added_by_journal = {}
    if not args.rebuild_only:
        added_rows, added_by_journal = fetch_new_papers(existing_dois, lookback_days=args.lookback_days)
        if added_rows:
            records.extend(added_rows)
            # Sort newest first by publication date while preserving deterministic order
            records.sort(key=lambda r: (str(r[3] or ''), str(r[0] or ''), str(r[13] or '')), reverse=True)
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

    UPDATE_LOG_PATH.write_text(json.dumps({
        'latest': run_entry,
        'history': sync_history
    }, ensure_ascii=False, indent=2), encoding='utf-8')

    save_canonical_excel(headers, records, sync_history)
    meta, papers_slim = build_analytics_payload(records, run_entry)
    render_atlas_html(meta, papers_slim)
    render_static_pngs(meta)

    yr_span = f"{meta['summary']['years'][0]}–{meta['summary']['years'][-1]}"
    update_portal_counts(len(records), meta['summary']['full_abs'], yr_span, run_entry['last_updated_date'])
    print(f"[DONE] Monthly sync pipeline complete! Total={len(records):,}, Added=+{len(added_rows)}")


if __name__ == '__main__':
    main()
