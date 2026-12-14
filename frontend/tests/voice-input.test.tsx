// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'

type FakeRecognizer = {
  recognizing: ((sender: unknown, event: { result: { text: string } }) => void) | null
  recognized: ((sender: unknown, event: { result: { text: string; reason: number } }) => void) | null
  canceled: ((sender: unknown, event: { reason: number; errorCode: number }) => void) | null
  stopCompletion: (() => void) | null
  startCompletion: (() => void) | null
  start: ReturnType<typeof vi.fn>
  stop: ReturnType<typeof vi.fn>
  close: ReturnType<typeof vi.fn>
}

const mic = vi.hoisted(() => ({
  start: vi.fn(), stop: vi.fn(), stream: { getTracks: () => [] }, supported: true,
}))
const sdkState = vi.hoisted(() => ({
  current: null as FakeRecognizer | null,
  stream: null as unknown,
  token: '', region: '', language: '', autoStop: true, autoStart: true,
}))

vi.mock('voice-glow', () => ({
  VoiceBeam: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  useMicrophone: () => ({ ...mic, state: 'live', error: null }),
}))
vi.mock('voice-ring', () => ({
  VoiceRing: ({ stream }: { stream: unknown }) => <div data-testid="voice-ring" data-shared-stream={stream === mic.stream} />,
}))
vi.mock('microsoft-cognitiveservices-speech-sdk', () => ({
  SpeechConfig: {
    fromAuthorizationToken: (token: string, region: string) => {
      sdkState.token = token
      sdkState.region = region
      return {
        set speechRecognitionLanguage(value: string) { sdkState.language = value },
        close: vi.fn(),
      }
    },
  },
  AudioConfig: {
    fromStreamInput: (stream: unknown) => {
      sdkState.stream = stream
      return { close: vi.fn() }
    },
  },
  SpeechRecognizer: class {
    recognizing = null
    recognized = null
    canceled = null
    sessionStopped = null
    stopCompletion: (() => void) | null = null
    startCompletion: (() => void) | null = null
    start = vi.fn((complete?: () => void) => {
      if (sdkState.autoStart) complete?.()
      else this.startCompletion = complete ?? null
    })
    stop = vi.fn((complete?: () => void) => {
      if (sdkState.autoStop) complete?.()
      else this.stopCompletion = complete ?? null
    })
    close = vi.fn()
    startContinuousRecognitionAsync = this.start
    stopContinuousRecognitionAsync = this.stop
    constructor() { sdkState.current = this as FakeRecognizer }
  },
  ResultReason: { RecognizedSpeech: 3 },
  CancellationReason: { Error: 1 },
}))

import { VoiceInput } from '../src/components/VoiceInput'

function Harness({ id, submitted, sessionId = 'session-one' }: {
  id: string; submitted: () => void; sessionId?: string | null
}) {
  const [value, setValue] = useState('初稿')
  return <form onSubmit={(event) => { event.preventDefault(); submitted() }}>
    <label htmlFor={id}>內容</label>
    <VoiceInput id={id} sessionId={sessionId} value={value} onChange={setValue} />
    <button type="button" onClick={() => setValue('外部更新的草稿')}>外部更新草稿</button>
    <button type="submit">送出</button>
  </form>
}

function textbox(): HTMLTextAreaElement {
  return screen.getByRole('textbox', { name: '內容' }) as HTMLTextAreaElement
}

async function begin() {
  fireEvent.click(screen.getByRole('button', { name: '開始語音輸入' }))
  await waitFor(() => expect(screen.getByRole('dialog', { name: '語音輸入' }).textContent).toContain('正在聆聽'))
  expect(sdkState.current).not.toBeNull()
}

beforeEach(() => {
  Object.defineProperty(window, 'matchMedia', { configurable: true, value: () => ({
    matches: false, addEventListener: () => {}, removeEventListener: () => {},
  }) })
  sdkState.current = null
  sdkState.stream = null
  sdkState.token = ''
  sdkState.region = ''
  sdkState.language = ''
  sdkState.autoStop = true
  sdkState.autoStart = true
  mic.start.mockReset().mockResolvedValue(mic.stream)
  mic.stop.mockReset()
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
    ok: true, status: 200,
    json: async () => ({ token: 'short-token', region: 'eastasia', expires_in: 600 }),
  }))
  Object.defineProperty(window, 'SpeechRecognition', { configurable: true, value: undefined })
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe.each(['advisor-answer', 'school-question'])('%s Azure voice composer', (id) => {
  it('uses one microphone stream and returns editable text without automatic submission', async () => {
    const submitted = vi.fn()
    render(<Harness id={id} submitted={submitted} />)
    await begin()
    expect(fetch).toHaveBeenCalledWith('/api/sessions/session-one/speech/token', {
      method: 'POST', signal: expect.any(AbortSignal),
    })
    expect(sdkState.token).toBe('short-token')
    expect(sdkState.region).toBe('eastasia')
    expect(sdkState.language).toBe('zh-TW')
    expect(sdkState.stream).toBe(mic.stream)
    expect(screen.getByTestId('voice-ring').getAttribute('data-shared-stream')).toBe('true')
    act(() => sdkState.current?.recognizing?.(null, { result: { text: '學生' } }))
    expect(screen.getByRole('status').textContent).toContain('學生')
    act(() => sdkState.current?.recognized?.(null, { result: { text: '學生宿舍', reason: 3 } }))
    fireEvent.click(screen.getByRole('button', { name: /停止並回填/ }))
    await waitFor(() => expect(textbox().value).toBe('初稿 學生宿舍'))
    expect(submitted).not.toHaveBeenCalled()
    fireEvent.change(textbox(), { target: { value: '修正後的問題' } })
    expect(textbox().value).toBe('修正後的問題')
  })
})

it('sends the selected English locale to Azure Speech', async () => {
  render(<Harness id="advisor-answer" submitted={vi.fn()} />)
  fireEvent.change(screen.getByLabelText('語音語言'), { target: { value: 'en-US' } })
  await begin()
  expect(sdkState.language).toBe('en-US')
})

it('waits for Azure stop completion before committing the transcript', async () => {
  sdkState.autoStop = false
  render(<Harness id="advisor-answer" submitted={vi.fn()} />)
  await begin()
  act(() => sdkState.current?.recognized?.(null, { result: { text: '住宿選擇', reason: 3 } }))
  fireEvent.click(screen.getByRole('button', { name: /停止並回填/ }))
  expect(textbox().value).toBe('初稿')
  expect(screen.getByRole('dialog', { name: '語音輸入' })).toBeTruthy()
  act(() => sdkState.current?.stopCompletion?.())
  await waitFor(() => expect(textbox().value).toBe('初稿 住宿選擇'))
})

it('preserves text and releases audio when Azure recognition is canceled', async () => {
  const submitted = vi.fn()
  render(<Harness id="school-question" submitted={submitted} />)
  await begin()
  act(() => {
    sdkState.current?.recognized?.(null, { result: { text: '學費多少', reason: 3 } })
    sdkState.current?.canceled?.(null, { reason: 1, errorCode: 3 })
  })
  await waitFor(() => expect(textbox().value).toBe('初稿 學費多少'))
  expect(screen.getByRole('alert').textContent).toContain('Azure Speech')
  expect(mic.stop).toHaveBeenCalled()
  expect(sdkState.current?.close).toHaveBeenCalled()
  expect(submitted).not.toHaveBeenCalled()
})

it('leaves typing available when the token endpoint is unavailable', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 503 }))
  render(<Harness id="advisor-answer" submitted={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: '開始語音輸入' }))
  await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('Azure Speech'))
  expect(textbox().value).toBe('初稿')
  expect(mic.start).not.toHaveBeenCalled()
})

it('keeps the existing draft if microphone permission is denied', async () => {
  mic.start.mockResolvedValue(null)
  render(<Harness id="advisor-answer" submitted={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: '開始語音輸入' }))
  await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('權限'))
  expect(textbox().value).toBe('初稿')
  expect(mic.stop).toHaveBeenCalled()
})

it('stops after five minutes and returns available words', async () => {
  vi.useFakeTimers()
  render(<Harness id="advisor-answer" submitted={vi.fn()} />)
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: '開始語音輸入' }))
    await Promise.resolve()
    await Promise.resolve()
    await Promise.resolve()
  })
  expect(screen.getByRole('dialog', { name: '語音輸入' })).toBeTruthy()
  act(() => sdkState.current?.recognized?.(null, { result: { text: '英文課程', reason: 3 } }))
  await act(async () => { vi.advanceTimersByTime(300_000) })
  expect(textbox().value).toBe('初稿 英文課程')
  expect(mic.stop).toHaveBeenCalled()
})

it('releases the microphone if Azure never starts recognition', async () => {
  sdkState.autoStart = false
  vi.useFakeTimers()
  render(<Harness id="advisor-answer" submitted={vi.fn()} />)
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: '開始語音輸入' }))
    await Promise.resolve()
    await Promise.resolve()
    await Promise.resolve()
  })
  expect(sdkState.current).not.toBeNull()
  await act(async () => { vi.advanceTimersByTime(15_000) })
  expect(screen.getByRole('alert').textContent).toContain('逾時')
  expect(textbox().value).toBe('初稿')
  expect(mic.stop).toHaveBeenCalled()
  act(() => sdkState.current?.startCompletion?.())
  expect(screen.queryByRole('dialog', { name: '語音輸入' })).toBeNull()
})

it('does not start twice while a token is pending and ignores completion after unmount', async () => {
  let resolveToken: ((response: unknown) => void) | null = null
  vi.stubGlobal('fetch', vi.fn().mockImplementation(() => new Promise((resolve) => { resolveToken = resolve })))
  const { unmount } = render(<Harness id="advisor-answer" submitted={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: '開始語音輸入' }))
  fireEvent.click(screen.getByRole('button', { name: '開始語音輸入' }))
  expect(fetch).toHaveBeenCalledTimes(1)
  unmount()
  await act(async () => resolveToken?.({ ok: true, status: 200, json: async () => ({
    token: 'late-token', region: 'eastasia', expires_in: 600,
  }) }))
  expect(mic.start).not.toHaveBeenCalled()
  expect(sdkState.current).toBeNull()
})

it('releases the active recognizer and microphone when the composer unmounts', async () => {
  const { unmount } = render(<Harness id="advisor-answer" submitted={vi.fn()} />)
  await begin()
  const recognizer = sdkState.current
  unmount()
  expect(recognizer?.close).toHaveBeenCalledTimes(1)
  expect(mic.stop).toHaveBeenCalled()
})

it('can cancel while the token request is pending and ignores its late response', async () => {
  let resolveToken: ((response: unknown) => void) | null = null
  vi.stubGlobal('fetch', vi.fn().mockImplementation(() => new Promise((resolve) => { resolveToken = resolve })))
  render(<Harness id="advisor-answer" submitted={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: '開始語音輸入' }))
  expect(screen.getByRole('dialog', { name: '語音輸入' }).textContent).toContain('正在連線')
  expect(textbox().disabled).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: '取消語音輸入' }))
  expect(screen.queryByRole('dialog', { name: '語音輸入' })).toBeNull()
  expect(textbox().disabled).toBe(false)
  expect((vi.mocked(fetch).mock.calls[0][1] as RequestInit).signal?.aborted).toBe(true)
  await act(async () => resolveToken?.({ ok: true, status: 200, json: async () => ({
    token: 'late-token', region: 'eastasia', expires_in: 600,
  }) }))
  expect(mic.start).not.toHaveBeenCalled()
  expect(textbox().value).toBe('初稿')
})

it('times out an unresolved token request and restores text input', async () => {
  vi.useFakeTimers()
  vi.stubGlobal('fetch', vi.fn().mockImplementation(() => new Promise(() => {})))
  render(<Harness id="advisor-answer" submitted={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: '開始語音輸入' }))
  await act(async () => { vi.advanceTimersByTime(15_000) })
  expect(screen.getByRole('alert').textContent).toContain('逾時')
  expect(screen.queryByRole('dialog', { name: '語音輸入' })).toBeNull()
  expect(textbox().disabled).toBe(false)
})

it('stops a late microphone stream after cancellation', async () => {
  let resolveStream: ((stream: unknown) => void) | null = null
  const stopTrack = vi.fn()
  mic.start.mockImplementation(() => new Promise((resolve) => { resolveStream = resolve }))
  render(<Harness id="advisor-answer" submitted={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: '開始語音輸入' }))
  await waitFor(() => expect(mic.start).toHaveBeenCalledTimes(1))
  fireEvent.click(screen.getByRole('button', { name: '取消語音輸入' }))
  await act(async () => resolveStream?.({ getTracks: () => [{ stop: stopTrack }] }))
  expect(stopTrack).toHaveBeenCalledTimes(1)
  expect(sdkState.current).toBeNull()
  expect(textbox().value).toBe('初稿')
})

it('waits for an old microphone permission request before retrying capture', async () => {
  let resolveFirstStream: ((stream: unknown) => void) | null = null
  const oldTrackStop = vi.fn()
  const secondStream = { getTracks: () => [] }
  mic.start.mockImplementationOnce(() => new Promise((resolve) => { resolveFirstStream = resolve }))
    .mockResolvedValueOnce(secondStream)
  render(<Harness id="advisor-answer" submitted={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: '開始語音輸入' }))
  await waitFor(() => expect(mic.start).toHaveBeenCalledTimes(1))
  fireEvent.click(screen.getByRole('button', { name: '取消語音輸入' }))
  fireEvent.click(screen.getByRole('button', { name: '開始語音輸入' }))
  await act(async () => { await Promise.resolve(); await Promise.resolve(); await Promise.resolve() })
  expect(mic.start).toHaveBeenCalledTimes(1)
  await act(async () => resolveFirstStream?.({ getTracks: () => [{ stop: oldTrackStop }] }))
  await waitFor(() => expect(mic.start).toHaveBeenCalledTimes(2))
  await waitFor(() => expect(screen.getByRole('dialog', { name: '語音輸入' }).textContent).toContain('正在聆聽'))
  expect(oldTrackStop).toHaveBeenCalledTimes(1)
  expect(sdkState.stream).toBe(secondStream)
})

it('does not overwrite a draft externally changed while Azure is starting', async () => {
  let resolveToken: ((response: unknown) => void) | null = null
  vi.stubGlobal('fetch', vi.fn().mockImplementation(() => new Promise((resolve) => { resolveToken = resolve })))
  render(<Harness id="advisor-answer" submitted={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: '開始語音輸入' }))
  fireEvent.click(screen.getByRole('button', { name: '外部更新草稿' }))
  expect(textbox().value).toBe('外部更新的草稿')
  await act(async () => resolveToken?.({ ok: true, status: 200, json: async () => ({
    token: 'late-token', region: 'eastasia', expires_in: 600,
  }) }))
  expect(mic.start).not.toHaveBeenCalled()
  expect(textbox().value).toBe('外部更新的草稿')
})

it('blocks form submission while voice recognition is active', async () => {
  const submitted = vi.fn()
  render(<Harness id="advisor-answer" submitted={submitted} />)
  await begin()
  fireEvent.submit(textbox().form!)
  expect(submitted).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: /停止並回填/ }))
  fireEvent.submit(textbox().form!)
  expect(submitted).toHaveBeenCalledTimes(1)
})

it('keeps manual text input when there is no local session', async () => {
  render(<Harness id="school-question" submitted={vi.fn()} sessionId={null} />)
  fireEvent.click(screen.getByRole('button', { name: '開始語音輸入' }))
  await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('工作階段'))
  expect(textbox().value).toBe('初稿')
  expect(fetch).not.toHaveBeenCalled()
})
