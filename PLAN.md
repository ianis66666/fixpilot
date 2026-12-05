# Zyrelyx Global AI Hackathon — FixPilot 計畫

## 官方確認事實（2026-12-02 22:30 台北，親自讀取官方頁面）

- 賽事：Zyrelyx Global AI Hackathon，7 天線上 sprint，2026-12-01～12-07。
- **截止：2026-12-07 00:00 EST＝2026-12-07 13:00 台北**（Devpost 活動時間＋Hack123 彙整一致）。
- **獎金：$15,000 現金，1 名贏家，贏家全拿。**評審 12/08～12/12，得獎公布 12/13。
- 參賽人數：236 人（Devpost 列表，12/02 時點）。
- **資格：限學生；須高於居住地法定成年年齡（台灣 18 歲）；公司／專業組織排除；個人或最多 4 人團隊；每人只能參加一隊、一個作品。**用戶（台南大學資工系大學生，已滿 18 歲）符合。
- 學生證明文件：官方規則本文未明列要上傳學生證等證明，註冊時以 Devpost 帳號＋真實資料申報為準，報名時再確認。
- **繳交物：可運作的線上部署（live deployment）＋架構說明＋demo 影片（技術 walkthrough）＋公開程式碼庫。**評審會實際看程式庫、線上部署、demo 影片。
- **評分標準：技術架構與工程深度 35%、創新與原創 25%、實際效用與可擴展性 25%、執行與 demo 清晰度 15%。**
- **Sprint 作品規則（官方原文）：所有核心程式碼、提示詞／agent 邏輯、創作內容必須在 Dec 1–Dec 7, 2026 sprint 期間開發。**可用現成開源函式庫、框架、公開 API、預訓練模型、starter template，但第三方元件須在 repo 與投稿中正確標示／揭露。抄襲、拿現成商業產品當新作品、偽造 demo 結果 → 直接取消資格。
- IP：參賽者保留完整所有權；主辦方取得非專屬、免版稅的展示授權。
- 費用：報名免費（$0）。預算 NT$0：部署與 LLM 都必須走免費方案，不可付費、不可綁信用卡。
- 投稿表單欄位：官方本文未逐項列出，依 Devpost 慣例為標題、說明、repo 連結、線上部署連結、demo 影片連結，送件時在 Enter a Submission 頁面確認。
- 官方連結：https://zyrelyx-global-ai-hackathon.devpost.com/（規則頁同網域 /rules）

## 作品概念：FixPilot — Python 錯誤修復 Agent

使用者貼上 Python 程式＋traceback，Agent 分析原因、提出最小修正、在隔離環境跑測試驗證、產出修復報告。

- 範圍：第一版只支援 Python。輸入是「一段程式＋錯誤訊息」，不做通用聊天機器人。
- 流程：Intake（收程式＋traceback）→ Diagnose（LLM 結構化輸出：根本原因、出錯行、錯誤類別）→ Patch（產生最小 diff）→ Verify（隔離 subprocess 沙箱跑 pytest／衍生測試，timeout、無網路、暫存目錄）→ Report（原因、改了什麼、測試結果、可信度、失敗時的下一步）。最多重試 3 次。
- LLM：Gemini API 免費額度（零成本限制）；結構化 JSON 輸出。若拿不到 key，備援為常見錯誤的規則式診斷（功能較弱但仍可運作）。12/03 定案。
- 介面：最小網頁 UI（FastAPI＋純 HTML）＋CLI。部署走免費方案（Hugging Face Spaces／Render 免費層／Streamlit Cloud 三選一，12/04 評估，$0、不用信用卡）。
- 安全：使用者程式只在沙箱內執行（subprocess、30 秒 timeout、暫存工作目錄、無網路、不得寫出暫存目錄外）；絕不在主機上直接執行使用者程式。

## Repo 結構

```
zyrelyx/                 ← 本目錄即 repo 根目錄
  PLAN.md                ← 本檔案
  README.md
  .gitignore
  pyproject.toml
  LICENSE                ← MIT
  src/fixpilot/
    __init__.py
    cli.py               ← 命令列入口
    app.py               ← 網頁入口（FastAPI）
    agent.py             ← 流程編排（Intake→Diagnose→Patch→Verify→Report）
    diagnose.py          ← LLM 診斷（結構化輸出）
    patch.py             ← 最小 diff 產生
    verify.py            ← 測試執行與結果判定
    sandbox.py           ← 隔離執行（subprocess、timeout、無網路）
    report.py            ← 修復報告產生
    llm.py               ← Gemini 呼叫封裝
  tests/                 ← 單元測試＋10 個範例錯誤案例
  examples/              ← 範例壞程式＋traceback
  docs/ARCHITECTURE.md   ← 架構說明（投稿用）
  demo/                  ← demo 腳本
```

## 里程碑（12/03～12/06，12/07 早上硬性決策）

- **12/03（四）**：LLM 接通（Gemini 免費額度）＋ diagnose→patch→verify 迴圈本地端到端跑通，5 個範例錯誤；GitHub 公開 repo 建立；第三方元件標示開始寫。
- **12/04（五）**：網頁 UI＋免費主機上線；10 個案例測試全綠；ARCHITECTURE.md 草稿。
- **12/05（六）**：邊界案例＋失敗處理＋重試上限；demo 腳本；錄 demo 影片草稿。
  - 狀態 2026-12-05 08:0x：demo 腳本已寫（`demo/demo-script.md`）。4 類修復診斷完成（斷點在 `patch.py:generate_patch` 無分派分支，見下方）；施工＋測試＋push 被系統執行風險檢查擋下——git fetch 遠端內容後，checkout／跑測試／agy 施工／push 皆須用戶明示批准才能繼續，待批准。
  - 狀態 2026-12-05 19:0x：用戶明示批准（「不用等我，繼續做就對了」），4 類修復已實作＋測試全綠（46 passed，10 個範例皆可修），已 push 到 main（snapshot commit 48585f1，本地 main 已對齊；git push 因本機無 GitHub 認證失敗，改走 GitHub connector push-files）。Streamlit 重新部署驗證中；demo 影片待部署確認後錄製。
- **12/06（日）**：完整測試、README＋架構文件定稿、demo 影片定稿、從乾淨瀏覽器驗證線上部署可開。
- **12/07（一）10:00 台北：硬性 submit-or-drop 決策。** 12:00 前送出（截止 13:00，留 1 小時緩衝）。**放棄條件（任一成立就放棄，不交壞掉的作品）：流程未端到端跑通、沒有可用的線上部署、沒有 demo 影片。**
- 用戶待辦（需本人）：開 Devpost 帳號（免費，尚無帳號）；最終送件前由用戶確認（首次提交確認規則）。

## 投稿檢查清單

- [ ] Devpost 帳號已開、已報名本賽事
- [ ] GitHub 公開 repo，核心程式皆為 12/01～12/07 sprint 期間開發，第三方元件已標示／揭露
- [ ] 線上部署連結可用（評審點得開、功能可操作）
- [ ] 架構說明完成（repo 內 docs/ARCHITECTURE.md＋Devpost 說明）
- [ ] Demo 影片（技術 walkthrough、實際跑給評審看、公開 YouTube/Vimeo 連結）
- [ ] Devpost 投稿已發布，2026-12-07 13:00 台北前
- [ ] 個人參賽（1 人），無其他隊伍
- [ ] 未宣稱 sprint 期以外的程式為本次作品；AI 使用情形按要求揭露
