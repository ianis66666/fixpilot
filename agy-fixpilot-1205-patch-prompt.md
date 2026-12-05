# 任務：FixPilot 12/05 — 實作 4 種錯誤的自動修復（AttributeError / ValueError / FileNotFoundError / SyntaxError）

工作目錄：`/home/hatch/workspace/zyrelyx/`。目前在 `main` 分支（ed5b9c1），12/04 的工作（tests/、demo/、DEPLOY-1204.md 等）已 staged 尚未 commit。**不要 commit、不要 push、不要切換分支、不要碰 token、不要開瀏覽器。有問題自己決定，不要問。**

## 現況（診斷已完成，不用重做）
- `src/fixpilot/patch.py` 的 `generate_patch()`（約 L792）只 dispatch 6 種錯誤：NameError、IndexError、KeyError、ZeroDivisionError、TypeError、ImportError/ModuleNotFoundError。AttributeError、ValueError、FileNotFoundError、SyntaxError 會 fall through 回傳原程式碼，agent 標記 failed。
- 這 4 種的規則式診斷器已存在於 `src/fixpilot/diagnose.py`（`_diagnose_attribute_error` L249、`_diagnose_value_error` L286、`_diagnose_file_not_found` L347、`_diagnose_syntax_error` L368），不用改。
- `examples/` 下 10 個範例每目錄有 broken.py、traceback.txt、expected.txt。4 個目標範例如下（已驗證內容，先讀它們，不要憑空猜）：
  - `attribute_error`：`text.uppr()`，traceback 有 `AttributeError: 'str' object has no attribute 'uppr'. Did you mean: 'upper'?`，expected `HELLO`
  - `value_error`：`int(raw)`，`parse_price("9.99")`，traceback `ValueError: invalid literal for int() with base 10: '9.99'`，expected `9.99`
  - `file_not_found`：`with open(path) as fh:`，`load_config("config.txt")`，traceback `FileNotFoundError: [Errno 2] No such file or directory: 'config.txt'`，expected `config missing`
  - `syntax_error`：`if n > 0` 缺冒號，traceback `SyntaxError: expected ':'`（line 2），expected `positive`
- Baseline：`.venv/bin/python -m pytest tests/ -q` 目前 **38 passed, 10 subtests passed**。改完必須全綠，不能退步。

## 要做的事（只做這四項）
1. **`src/fixpilot/patch.py`：新增 4 個 patch 函式，風格照現有 helper（回傳 `tuple[list[str], str] | None`，找不到安全修復就回傳 `None`），並在 `generate_patch()` 的 dispatch 加上這 4 種：**
   - `_patch_attribute_error(lines, error_line, message, diagnosis)`：從 message 解析 `has no attribute 'X'`，優先用 `Did you mean: 'Y'` 的建議；沒有建議時，若物件型別是 str/list/dict/set/tuple/int/float/bytes，用 `difflib.get_close_matches` 對該型別的 `dir()` 找最接近的屬性（cutoff 0.6）。在 error_line（找不到就掃全檔）把 `.X` 換成 `.Y`（只換第一處，用 regex `\.X\b`）。
   - `_patch_value_error(lines, error_line, message, diagnosis)`：只處理 `invalid literal for int() with base 10: 'LIT'` 且 `float(LIT)` 成功、`int(LIT)` 失敗的情況（例如 `'9.99'`）：把 error line 上的 `int(` 換成 `float(`（第一處）。其他 ValueError 回傳 `None`。
   - `_patch_file_not_found(lines, error_line, message, diagnosis)`：找 error line 附近的 `with open(...) as ...:` 陳述式（及其 suite，照縮排判斷範圍），整段往內縮一層包進 `try:`，後面加 `except FileNotFoundError:`；若在 function 內就 `return "<stem> missing"`，否則 `print("<stem> missing")`。stem 取自 traceback message 的檔名（`'config.txt'` → `config`），沒有就取 `open()` 的字串字面值參數，再沒有就用 `file`。若該 `with` 已經在 `try:` 內，回傳 `None`。不要為了 stem 加 `import os`（stem 用字串字面值寫死即可）。
   - `_patch_syntax_error(lines, code, error_line, message, diagnosis, traceback_text=None)`：只處理 `expected ':'`。先用 `ast.parse(code)` 拿 SyntaxError 的 `lineno`/`offset`，在該行 `min(offset-1, len(line))` 位置插入 `:`；若 ast 沒報錯，fallback 解析 traceback 的 `^` caret 行（caret index + 1 即插入位置，clamp 到行長）與前面的 `File ..., line N`。目標行已以 `:` 結尾就回傳 `None`。其他語法錯誤回傳 `None`。
   - 注意：`generate_patch()` 最後會用 `_is_valid_python()` 擋掉語法壞掉的 patch（這是既有保護，不要動）。SyntaxError 的 patch 必須通過這層才算數。
2. **`tests/test_agent.py`：把 `attribute_error`、`value_error`、`file_not_found`、`syntax_error` 從 `DIAGNOSIS_ONLY_EXAMPLES` 移到 `EXAMPLE_NAMES`，並更新 `test_diagnosis_only_examples_diagnose_and_fail_cleanly`（4 個範例不再是 diagnosis-only：改成 assert `DIAGNOSIS_ONLY_EXAMPLES` 已空、且全部 10 個範例都在 `EXAMPLE_NAMES` 裡；失敗路徑已有 `test_unfixable_code_returns_failed_with_next_steps` 覆蓋，不用重寫）。`test_http_health_and_fix_endpoint` 裡 `len(examples) == 10` 的 assert 不用動（本來就是 10）。
3. **`tests/test_patch.py`：為 4 個新 patcher 各加至少一個 unit test**（直接測 `generate_patch`，用各範例的 broken.py + traceback.txt；assert patched_code 含預期修改且 `_is_valid_python` 通過）。
4. **驗證：跑 `.venv/bin/python -m pytest tests/ -q`，必須全綠。** 另外手動跑一次 `fix()`（`use_llm=False`）確認 4 個範例都 `status == "fixed"` 且 stdout 等於 expected.txt（pytest 的 `test_all_fixable_examples_fixed_and_verified` 已覆蓋，跑過即算）。

## 禁止事項
- 不要改 `diagnose.py`、`agent.py`、`verify.py`、`sandbox.py`、`app.py`、`streamlit_app.py`、`examples/` 的任何檔案。
- 不要 commit、push、改 git 設定、動 token 檔案（`~/.gemini/` 下任何檔案一律不碰）。
- 不要用瀏覽器、不要裝套件（`.venv` 已有 pytest + fastapi + streamlit）。

## 回報（結束時用中文簡述）
改了哪幾個函式、pytest 結果（幾 passed、幾 failed）、4 個範例各自的修復結果（fixed/failed + 輸出是否等於 expected）。若有任何一個範例修不好，說清楚是哪個、卡在哪一步，不要硬湊。
