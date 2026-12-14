# 참고 문헌·보고서 (조사 2026-10-13, 서브에이전트가 직접 열어 확인한 범위 표시)

| id | 출처 | 확인 | 이 실험실에 주는 점 |
|---|---|---|---|
| S1 | 한은수·윤성욱·김지수(2026) 배추 가격 예측력 개선 연구, KREI E2026-01 https://repository.krei.re.kr/handle/2018.oak/33211 | PDF 본문 | STL 분해 후 ETS·ARIMA(X)·NNAR 예측조합 → 원자료 단일보다 RMSE 3.9~6.8%↓. 조합 방식(평균·중앙값·MSE가중) 차이 작음. 단, MDM 검정에서 분해-조합과 원자료-조합의 차이는 유의하지 않음(표 5-6), 공통월에서는 KREI 관측 전망(RMSE 2,362.6)이 알고리즘(2,623.2~2,654.0)보다 낮음(표 6-1). 급변기 확률예측 권고 |
| S2 | 김원태·문홍성·이미숙(2026) 양파 가격 예측 고도화를 위한 인공지능(AI) 활용방안 연구, KREI E2026-03 https://repository.krei.re.kr/handle/2018.oak/33291 | PDF 일부 | 월별 XGBoost가 모든 지표에서 최고(RMSE 179.6; SARIMA 184.9, SARIMA-XGB 181.7, 세 모형 간 DM 유의차 없음), STL-ARIMA-XGB 280.1. 기존 관측 전망은 저장→햇양파 전환기(3·5·6월)에 오차가 커지고 구축 모형이 시점별로 대체로 우수했으나 전체 개선은 크지 않음(표 5-7). 반입량·저장·기상 중요 |
| S3 | Park & Hong(2026) Onion wholesale price forecasting, KJOAS 53(3) https://doi.org/10.7744/kjoas.530305 | 본문 일부 | 일별 walk-forward에서 ARIMA·GRU 최고, 재귀 XGBoost는 기간 길수록 악화, VMD는 누출 의심 |
| S4 | 박종현 외(2023) 중장기 농산물 가격 다단계 예측, 한국컴퓨터정보학회논문지 28(2) https://doi.org/10.9708/jksci.2023.28.02.201 | 초록 | Direct·Hybrid(DirRec)·MIMO 비교, Hybrid 우수 |
| S5 | Yin et al.(2020) STL-ATTLSTM, Agriculture 10(12):612 https://doi.org/10.3390/agriculture10120612 | 초록 | 5품목 월별, STL로 정확도 12%↑ |
| S9 | 뉴시스(2022.01.17) aT AI 가격예측 | 본문 | 2022.3 농넷 앱에 도매가격 예측 통합 계획 |
| S10 | Makridakis et al.(2018) M4, IJF 34(4) https://doi.org/10.1016/j.ijforecast.2018.06.001 | 초록 | 상위 다수가 조합, 순수 ML은 조합 기준 못 이김 |
| S11 | Makridakis et al.(2022) M5 accuracy, IJF 38(4) https://doi.org/10.1016/j.ijforecast.2021.11.013 | 프리프린트 본문 | 상위 대부분 LightGBM, 재귀+비재귀 여러 모형 평균 |
| S12 | Ben Taieb et al.(2012) multi-step strategies (NN5) https://doi.org/10.48550/arXiv.1108.3259 | 초록 | MIMO 우수, 계절성 제거가 일관되게 도움 |
| S13 | Montero-Manso & Hyndman(2021) IJF 37(4) https://doi.org/10.1016/j.ijforecast.2021.03.004 ; Hewamalage et al.(2022) https://arxiv.org/abs/2012.12485 | 초록 | 여러 계열 함께 학습하는 글로벌 모델 |
| S14 | Wang, Hyndman, Li, Kang(2023) Forecast combinations 50-year review, IJF 39(4) | 초록 | 단순 평균의 강점(combination puzzle), 시간가변 가중 |
| S15 | Gibbs & Candès(2021) ACI, NeurIPS ; Angelopoulos et al.(2023) Conformal PID arXiv 2307.16895 ; Romano et al.(2019) CQR arXiv 1905.03222 ; Ansari et al.(2024) Chronos arXiv 2403.07815 ; N-HiTS arXiv 2201.12886 | 초록·README | 분포가 바뀌어도 포함률을 맞추는 구간, 무학습 기초모델 |

농넷 현행 예측모형의 구조·정확도를 밝힌 공개 기술 문서는 찾지 못함.

## 우선순위(조사 결론)
1. 적응형 conformal(ACI) 구간 + 포함률 리포트
2. 5품목 글로벌 LightGBM(log 비율 목표, item 범주, 최근 가중)
3. MSTL 분해 + ETS/ARIMA/Theta 조합
4. 결합층 개선(수축 λ, 중앙값·절사평균)
5. Chronos-Bolt-small 무학습(속도 측정 후)
6. ETS + 잔차 LightGBM 하이브리드

## 화면에서 바꿀 파라미터(기본값)
- 7일 중앙값: 창 3~20(7), 중앙값/평균
- 계절 단순 예측: 참조 연수 2~5(3), 평균/중앙값
- 유사 과거: k 5~50(20), 계절창 ±15~90일(45), 결합 평균/중앙값
- ETS: 학습창 120~750(250), 추세 없음/가법/감쇠
- Ridge: alpha 0.01~100(10)
- LightGBM: 트리 100~1000(400), 학습률 0.01~0.1(0.04), 잎 7~63(15), 최소 표본 10~100(40), 목적 L1/L2/Huber, 특징 세트, 최근 가중 반감기
- 앙상블: top-k 1~6(3), 평가창 3~24개월(12), 수축 λ 0~1
- 구간: 포함률 50~95%(80), 방식 고정 분위수/ACI(gamma)
