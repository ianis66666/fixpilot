# FixPilot Demo Script — 2–3 min Technical Walkthrough

> 錄製地點：線上 app https://fixpilot-nx7vssi5ucpciltnedgdbx.streamlit.app/
> 口白：英文（評審看英文）。全程實機操作，不剪接造假。
> ⚠️ 依賴：第二段（AttributeError）需要 12/05 修復合併並由 Streamlit Cloud
> 重新部署後才能錄。若修復尚未上線，先只錄第一段，或等部署完成再錄全片。
> 錄前檢查：開無痕視窗確認 app 打得開；`/health` 回 `{"status":"ok"}`。

## 0:00–0:20 — 開場（畫面：app 首頁）

口白：
"FixPilot is a Python error-fix agent. You paste broken code and a traceback,
it diagnoses the root cause, proposes a minimal patch, and verifies the fix
in an isolated sandbox — no code ever runs on the host."

操作：畫面停在標題 "FixPilot — Python Error-Fix Agent"，滑鼠掃過輸入區。

## 0:20–1:20 — 範例一：ModuleNotFoundError（已上線，可錄）

操作：
1. 範例下拉選 `module_not_found`（`import requests` 但未安裝的程式）。
2. 點 **Run**。
3. 等結果出現，依序停留：
   - **Diagnosis**：類別 ModuleNotFoundError，根本原因：缺少 `requests` 套件。
   - **Proposed Patch**：diff 只加一行 `import` 修正（重點：最小改動）。
   - **Sandbox Verification**：狀態 FIXED，stdout 顯示預期輸出。
   - **Fix Report**：摘要可信度與測試結果。

口白：
"First, a missing import. FixPilot diagnoses a ModuleNotFoundError, applies a
one-line patch, and re-runs the code in the sandbox. Status: fixed — the
program now prints the expected output. The patch touches exactly one line."

## 1:20–2:30 — 範例二：AttributeError（需 12/05 修復上線後）

操作：
1. 範例下拉選 `attribute_error`（`text.uppr()`，應為 `upper()`）。
2. 點 **Run**。
3. 停留重點：
   - **Diagnosis**：AttributeError，`'str' object has no attribute 'uppr'`，
     並指出 Python 自己的提示 "Did you mean: 'upper'?"。
   - **Proposed Patch**：diff 只有 `uppr` → `upper` 一處。
   - **Sandbox Verification**：狀態 FIXED，stdout 為 `HELLO`，與預期輸出一致。

口白：
"Second, a typo'd method call. The traceback itself suggests 'upper', and
FixPilot turns that hint into a one-character-class patch — `uppr` becomes
`upper`. Verified in the sandbox: the program prints HELLO, exactly as
expected. No other lines changed."

## 2:30–3:00 — 收尾（畫面：回到首頁或架構圖）

口白：
"Under the hood it's a Diagnose → Patch → Verify loop, up to three retries,
with every run isolated in a subprocess sandbox — 30-second timeout, no
network, temp directory only. The code is open source at
github.com/ianis66666/fixpilot, and the architecture is documented in the
repo. Thanks for watching."

畫面：最後 3 秒定格 repo 連結與 app 連結。

## 備註

- 若單段重錄失敗，整段重錄，不要剪接不同次執行的畫面拼成一次成功。
- 錄完檢查：兩段的 Sandbox Verification 皆為 FIXED，且 stdout 與
  `examples/<name>/expected.txt` 一致（ModuleNotFound、`HELLO`）。
- 成片 < 3 分鐘，上傳公開 YouTube，連結寫入 Devpost 投稿與 README。
