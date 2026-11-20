# Step 3 隱藏指定欄位實作計畫

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 隱藏 Step 3 的出發年、國籍、語言檢定日期與獨立語言級別評估日期，同時保留已存值與既有 API 資料格式。

**Architecture:** 只改 React 表單的呈現，保留 `FormValues`、`fromFacts`、儲存序列化與後端模型。同步調整一個既有前端測試案例，移除它對出發年輸入欄位的依賴；不新增測試。

**Tech Stack:** React、TypeScript、Vitest 測試檔（只更新既有案例，不執行測試）。

**Spec:** `docs/superpowers/specs/2026-11-20-step3-hide-optional-facts-and-dates-design.md`

## Global Constraints

- 修改限於 Step 3 的 `AdvisorFactsForm` 與依賴已隱藏出發年欄位的既有測試案例。
- 保留 `departure_year`、`nationality`、`taken_at`、`assessed_at` 的資料型別、載入狀態、API 格式及後端使用方式。
- 隱藏既有日期值仍留在表單狀態；新增語言資料不再收集日期。
- 不新增或執行測試；不提交變更。

## Review Focus

- 有舊日期的檢定或語言級別資料：移除輸入元件後，不能清除已載入的 `taken_at` 或 `assessed_at`。
- 新增檢定及語言級別資料：日期維持空值，既有儲存格式仍可表示 `null`。
- 已有出發年或國籍資料：不再顯示輸入欄位，也不清除後端 session 中的值。
- TOEFL iBT 已有日期：隱藏欄位後仍保留可用日期供現有相容性驗證讀取。

---

### Task 1: 隱藏 Step 3 指定表單欄位

**Files:**
- Modify: `frontend/src/components/AdvisorFactsForm.tsx`
- Modify: `frontend/tests/structured-facts.test.tsx`

**Interfaces:**
- Consumes: 現有 `FormValues`、`fromFacts`、`testPayload` 與儲存流程。
- Produces: Step 3 不渲染四種指定欄位；其餘事實載入、儲存與檢定輸入行為維持原契約。

- [x] **Step 1: 移除指定 JSX 欄位**

在 `AdvisorFactsForm.tsx` 移除「預計出發西元年份」、「國籍或護照身份」、「檢定日期」及「評估日期」四種 `<label>`。保留這些值在 `FormValues`、`fromFacts`、新增列預設值、validation 與 payload 組裝中的處理。

- [x] **Step 2: 調整既有結構化事實案例**

在 `frontend/tests/structured-facts.test.tsx` 的「saves multiple tests and leaves an empty GPA unknown」案例中，移除填寫出發年的操作及 `departure_year` payload 期待值；保留多筆檢定與空 GPA 的既有覆蓋。不要新增測試案例。

- [x] **Step 3: 檢查變更範圍與差異格式**

Run: `git diff --check`
Expected: no whitespace errors。檢視差異，確認四個輸入標籤已移除，`fromFacts`、`testPayload` 和日期相容性驗證仍保留；不執行測試。
