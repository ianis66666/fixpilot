# 任務：FixPilot 改寫為 Streamlit app（Streamlit Community Cloud 免費版部署用）

目標：讓 FixPilot 能部署在 Streamlit Community Cloud（免信用卡），取代被 Render 信用卡驗證擋下的部署。只建新檔案＋改一行設定，不動 agent。

工作目錄：`/home/hatch/workspace/zyrelyx/`。

## 現況（2026-12-03 10:50）
- FastAPI 版已完成且測試全過：`src/fixpilot/`（app.py、agent.py、diagnose.py、patch.py、verify.py、sandbox.py、report.py、llm.py、cli.py），`examples/` 下 10 個範例（每目錄 broken.py、expected.txt、traceback.txt），測試 38 passed。
- GitHub repo https://github.com/ianis66666/fixpilot 已有 FastAPI 版（46 檔）。
- Render 部署失敗：新帳號建免費服務也要綁信用卡驗證（$1 臨時授權），不能用。改走 Streamlit Community Cloud：免信用卡、從 GitHub repo 部署、免費版。
- Streamlit 尚未安裝在本機，需自行安裝才能 smoke test。

## 要做的事（只做這三項，不要新功能、不要改 agent 設計）
1. **新增 `streamlit_app.py` 在 repo 根目錄**（`/home/hatch/workspace/zyrelyx/streamlit_app.py`）。重用現有 agent 模組，不要複製 agent 邏輯：
   - 在檔案開頭把 `src` 加入 `sys.path`，再 `from fixpilot.agent import fix`。必須在從 repo 根目錄執行時可用（Streamlit Cloud 就是從 repo 根目錄跑）。
   - 先讀 `src/fixpilot/app.py` 的 `/fix` endpoint（約 207–260 行）與 `src/fixpilot/agent.py` 的 `fix()` 簽名（`fix(code, traceback=None, expected=None, use_llm=True, ...)`，回傳 dict 含 status、diagnosis、diff、patched_code、verify、report），照同一個呼叫方式用，不要憑空猜回傳格式。
   - 範例載入方式照 `app.py` 的 `EXAMPLES_DIR`（repo 根目錄下 `examples/`），下拉選單列出 10 個範例名稱；選了範例就把它的 broken.py／traceback.txt 帶入輸入框。
   - UI：標題＋一句話說明；下拉選單選範例「或」自行貼 code＋traceback；一個 Run 按鈕；跑完顯示 diagnosis、proposed patch（diff／patched_code）、sandbox 驗證結果（fixed／failed＋輸出）、fix report。
   - 金鑰：優先讀 `st.secrets["GEMINI_API_KEY"]`，沒有就 fallback 到 `os.environ`；若取到就寫入 `os.environ["GEMINI_API_KEY"]`（llm.py 是從環境變數讀 key 的）再呼叫 `fix(use_llm=True)`。若都沒有，以 `use_llm=False` 跑規則式模式，並在頁面上顯示清楚的提示（LLM 診斷已關閉、目前為規則式模式）。
2. **改 `requirements.txt`**：加一行 `streamlit`（版本不釘死，用 `streamlit>=1.40` 這類寬鬆寫法），保留原本的 `fastapi>=0.115`、`uvicorn>=0.30`。
3. **驗證**（全部要跑過，缺一不可）：
   - `python3 -m py_compile streamlit_app.py` 通過。
   - 現有 pytest 全套仍是 **38 passed**（一個都不能掉）。
   - 安裝 streamlit 後 `streamlit run streamlit_app.py --server.headless true` 起來，用 curl 確認頁面有回應，再把 server 停掉。
   - 若可行，用無 key 的規則式模式跑一個範例端到端（透過 app 的 agent 路徑，不是只測函式 import），確認回傳 fixed／failed 結果而不是 crash。

## 絕對不要動的東西
- `src/fixpilot/` 任何檔案、`examples/`、測試檔、其他現有檔案一律不改、不刪。只新增 `streamlit_app.py`、只改 `requirements.txt` 加一行。
- 不要碰帳號、不要切換任何帳號、不要部署到任何平台（部署由另外的 browser 任務做）。

## 回報
最後用中文簡短回報：新增／修改的檔案、py_compile 結果、pytest 結果（幾 passed）、smoke test 結果（curl 回應碼）、端到端範例結果（哪個範例、fixed 還是 failed）；若有失敗，貼出確切錯誤訊息與你試過的解法。
