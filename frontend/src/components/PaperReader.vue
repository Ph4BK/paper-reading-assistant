<script setup lang="ts">
import { ref, shallowRef, watch, onMounted, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { ArrowLeft, Plus, ChatDotRound, Delete, Loading } from '@element-plus/icons-vue'
import {
  GetPapers, GetSessions, CreateSession, DeleteSession, GetMessages,
} from '@/request/api'
import type { Paper, ChatSession, ChatMessageItem, Reference } from '@/request/api'
import { useUserstore } from '@/store/user'
import * as pdfjsLib from 'pdfjs-dist'
import { TextLayer } from 'pdfjs-dist'

// worker 文件放在 public/ 目录，直接作为静态资源引用
pdfjsLib.GlobalWorkerOptions.workerSrc = '/pdf.worker.min.mjs'

const props = defineProps<{ id: string }>()
const router = useRouter()
const userStore = useUserstore()

// ── 对话状态 ────────────────────────────────────────────────────────────────

const paper             = ref<Paper | null>(null)
const sessions          = ref<ChatSession[]>([])
const currentSession    = ref<ChatSession | null>(null)
const messages          = ref<ChatMessageItem[]>([])
const inputText         = ref('')
const sending           = ref(false)
const loadingMessages   = ref(false)
const messagesEndRef    = ref<HTMLElement | null>(null)
const expandedRefs      = ref<Record<number, boolean>>({})
const highlightedRef    = ref<string | null>(null)

let abortController: AbortController | null = null

function abortCurrentStream() {
  if (abortController) { abortController.abort(); abortController = null }
  sending.value = false
}

// ── PDF 渲染状态 ──────────────────────────────────────────────────────────────

const pdfDoc            = shallowRef<any>(null)
const totalPages        = ref(0)
const pdfLoading        = ref(false)
const pdfScrollContainer = ref<HTMLElement | null>(null)

// 存储每页的 canvas / text-layer DOM 元素
const canvasMap    = new Map<number, HTMLCanvasElement>()
const textLayerMap = new Map<number, HTMLElement>()

// 每段文字的精确几何（canvas 像素坐标）+ 文本，用于高亮
interface TextItem { str: string; x: number; y: number; w: number; h: number }
interface PageData { items: TextItem[]; strings: string[] }
const pageDataMap  = new Map<number, PageData>()

// ── 初始化 ────────────────────────────────────────────────────────────────────

onMounted(async () => {
  try {
    const res = await GetPapers()
    paper.value = res.papers.find(p => p.id === Number(props.id)) ?? null
    if (!paper.value) {
      ElMessage.error('论文不存在')
      router.push({ name: 'PaperList' })
      return
    }
    await loadSessions()
  } catch {
    ElMessage.error('加载失败')
  }
})

// 当 paper 设置后加载 PDF
watch(paper, async (p) => {
  if (!p) return
  await loadPdf(getPdfUrl(p.file_path))
})

// ── PDF 加载与渲染 ────────────────────────────────────────────────────────────

function getPdfUrl(filePath: string): string {
  const filename = filePath.replace(/\\/g, '/').split('/').pop()
  return `/api/papers/files/${paper.value?.user_id}/${filename}`
}

async function loadPdf(url: string) {
  pdfLoading.value = true
  canvasMap.clear()
  textLayerMap.clear()
  pageDataMap.clear()
  try {
    const loadTask = pdfjsLib.getDocument({ url, withCredentials: false })
    pdfDoc.value  = await loadTask.promise
    totalPages.value = pdfDoc.value.numPages
    await nextTick() // 让 Vue 渲染 canvas / text-layer 元素
    for (let i = 1; i <= totalPages.value; i++) {
      await renderPage(i)
    }
  } catch (e) {
    ElMessage.error('PDF 加载失败，请查看控制台')
    console.error('[PDF] load error:', e)
  } finally {
    pdfLoading.value = false
  }
}

async function renderPage(pageNum: number) {
  const canvas      = canvasMap.get(pageNum)
  const textLayerEl = textLayerMap.get(pageNum)
  if (!canvas || !textLayerEl || !pdfDoc.value) return

  const page       = await pdfDoc.value.getPage(pageNum)
  const naturalVp  = page.getViewport({ scale: 1 })
  const containerW = (pdfScrollContainer.value?.clientWidth ?? 800) - 24
  const scale      = Math.max(0.5, Math.min(containerW / naturalVp.width, 2.0))
  const viewport   = page.getViewport({ scale })

  canvas.width  = viewport.width
  canvas.height = viewport.height
  await page.render({ canvasContext: canvas.getContext('2d')!, viewport }).promise

  // 渲染文字层
  textLayerEl.innerHTML = ''
  textLayerEl.style.width  = `${viewport.width}px`
  textLayerEl.style.height = `${viewport.height}px`
  // pdf.js v4 必须设置 --scale-factor，否则 span 定位塌缩到 (0,0)
  textLayerEl.style.setProperty('--scale-factor', String(scale))

  try {
    const textContent = await page.getTextContent()

    // 渲染可选择的文字层（用于复制/选择，不再用于高亮定位）
    const tl = new TextLayer({
      textContentSource: textContent,
      container: textLayerEl,
      viewport,
    })
    await tl.render()

    // 直接从 textContent.items 计算每段文字的精确几何（canvas 像素坐标）
    const items: TextItem[] = []
    const strings: string[] = []
    for (const it of textContent.items as any[]) {
      if (typeof it.str !== 'string') continue
      // item.transform 是 PDF 文本空间矩阵，经 viewport 变换得到设备坐标
      const tx = pdfjsLib.Util.transform(viewport.transform, it.transform)
      const fontH = Math.hypot(tx[2], tx[3])   // 缩放后的字高
      const w = it.width * scale               // item.width 为 PDF 单位，乘缩放
      const x = tx[4]
      const yBaseline = tx[5]
      items.push({ str: it.str, x, y: yBaseline - fontH, w, h: fontH })
      strings.push(it.str)
    }
    pageDataMap.set(pageNum, { items, strings })
  } catch (e) {
    console.warn('[TextLayer]', e)
  }
}

// ── 文字高亮 ──────────────────────────────────────────────────────────────────

function clearHighlights() {
  document.querySelectorAll('.pdf-hl-box').forEach(el => el.remove())
}

// 用 textContent.items 的精确几何画高亮框（canvas 像素坐标）
function applyHighlight(item: TextItem, pageNum: number): HTMLElement | null {
  const pageInner = document.getElementById(`pdf-page-${pageNum}`)
    ?.querySelector('.pdf-page-inner') as HTMLElement | null
  if (!pageInner) return null

  const pad = 1
  const hl = document.createElement('div')
  hl.className = 'pdf-hl-box'
  hl.style.cssText = [
    'position:absolute',
    `left:${item.x - pad}px`,
    `top:${item.y - pad}px`,
    `width:${item.w + pad * 2}px`,
    `height:${item.h + pad * 2}px`,
    'background:rgba(255,220,0,0.45)',
    'border-radius:2px',
    'z-index:10',
    'pointer-events:none',
  ].join(';')
  pageInner.appendChild(hl)
  return hl
}

function highlightText(pageNum: number, refText: string) {
  clearHighlights()
  const data = pageDataMap.get(pageNum)
  if (!data?.items.length) {
    console.warn('[Highlight] no text data for page', pageNum)
    return
  }

  const { items, strings } = data

  // 归一化：小写、连字符/空白折叠为单空格（不 trim，保持长度可预测）
  const norm = (s: string) => s.toLowerCase().replace(/[-\s]+/g, ' ')

  // 逐 item 归一化后拼接，用归一化长度建索引，保证位置一一对应
  let pos = 0
  const ranges: { start: number; end: number }[] = []
  let combined = ''
  for (const s of strings) {
    const n = norm(s)
    ranges.push({ start: pos, end: pos + n.length })
    combined += n
    pos += n.length
  }

  // 不同前缀长度尝试匹配
  let matchStart = -1, matchEnd = -1
  for (const len of [200, 120, 80, 55, 35, 20]) {
    const needle = norm(refText.substring(0, len)).trim()
    if (needle.length < 8) continue
    const idx = combined.indexOf(needle)
    if (idx !== -1) {
      matchStart = idx
      matchEnd   = idx + needle.length
      break
    }
  }

  let firstHit: HTMLElement | null = null

  if (matchStart !== -1) {
    for (let i = 0; i < items.length; i++) {
      const { start, end } = ranges[i]
      if (end > matchStart && start < matchEnd) {
        const box = applyHighlight(items[i], pageNum)
        if (box && !firstHit) firstHit = box
      }
    }
  } else {
    // 兜底：高亮与 refText 有重叠的词组
    const normRef = norm(refText)
    for (let i = 0; i < items.length; i++) {
      const t = norm(strings[i]).trim()
      if (t.length > 5 && normRef.includes(t)) {
        const box = applyHighlight(items[i], pageNum)
        if (box && !firstHit) firstHit = box
      }
    }
  }

  if (firstHit) {
    firstHit.scrollIntoView({ behavior: 'smooth', block: 'center' })
  } else {
    console.warn('[Highlight] no match found')
  }
}

// ── 引用跳转 ──────────────────────────────────────────────────────────────────

function jumpToRef(msgId: number, refIdx: number) {
  // 仅标记蓝色，不自动展开也不滚动对话区
  highlightedRef.value = `${msgId}-${refIdx}`

  const msg = messages.value.find(m => m.id === msgId)
  const ref = msg?.references?.[refIdx]
  if (!ref) return

  // 跳转到 PDF 对应页
  document.getElementById(`pdf-page-${ref.page}`)
    ?.scrollIntoView({ behavior: 'smooth', block: 'start' })

  // 等 PDF 滚动稳定后高亮文字
  setTimeout(() => highlightText(ref.page, ref.text), 400)
}

// 事件委托：捕获消息气泡中的 [N] 点击
function handleCitationClick(e: MouseEvent) {
  const target = e.target as HTMLElement
  if (!target.classList.contains('citation-link')) return
  jumpToRef(parseInt(target.dataset.msg!), parseInt(target.dataset.idx!))
}

// ── 内容渲染 ──────────────────────────────────────────────────────────────────

function escapeHtml(text: string) {
  return text
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/\n/g, '<br>')
}

function renderContent(msg: ChatMessageItem) {
  const escaped = escapeHtml(msg.content)
  if (!msg.references?.length) return escaped
  return escaped.replace(/\[(\d+)\]/g, (_, num) => {
    const idx = parseInt(num) - 1
    if (idx >= 0 && idx < msg.references!.length)
      return `<span class="citation-link" data-msg="${msg.id}" data-idx="${idx}">[${num}]</span>`
    return `[${num}]`
  })
}

// ── Session 管理 ──────────────────────────────────────────────────────────────

async function loadSessions() {
  const res = await GetSessions(Number(props.id))
  sessions.value = res.sessions
  if (sessions.value.length > 0) await selectSession(sessions.value[0])
}

async function selectSession(session: ChatSession) {
  abortCurrentStream()
  currentSession.value = session
  loadingMessages.value = true
  try {
    const res = await GetMessages(session.id)
    messages.value = res.messages
    scrollToBottom()
  } finally {
    loadingMessages.value = false
  }
}

async function createNewSession() {
  if (!paper.value) return
  abortCurrentStream()
  try {
    const session = await CreateSession(paper.value.id)
    sessions.value.unshift(session)
    messages.value = []
    currentSession.value = session
  } catch {
    ElMessage.error('创建对话失败')
  }
}

async function deleteSession(session: ChatSession) {
  if (currentSession.value?.id === session.id) abortCurrentStream()
  try {
    await DeleteSession(session.id)
    sessions.value = sessions.value.filter(s => s.id !== session.id)
    if (currentSession.value?.id === session.id) {
      currentSession.value = sessions.value[0] ?? null
      messages.value = []
      if (currentSession.value) await selectSession(currentSession.value)
    }
  } catch {
    ElMessage.error('删除对话失败')
  }
}

// ── 发送消息 ──────────────────────────────────────────────────────────────────

async function sendMessage() {
  const content = inputText.value.trim()
  if (!content || sending.value) return
  if (!currentSession.value) await createNewSession()
  if (!currentSession.value) return

  messages.value.push({ id: Date.now(), role: 'user', content, references: null, created_at: new Date().toISOString() })
  inputText.value = ''
  scrollToBottom()

  const isFirstMessage = messages.value.length === 1
  sending.value = true
  abortController = new AbortController()

  const streamingMsg: ChatMessageItem = { id: Date.now() + 1, role: 'assistant', content: '', references: null, created_at: new Date().toISOString() }
  messages.value.push(streamingMsg)
  const streamingIdx = messages.value.length - 1

  try {
    const response = await fetch(`/api/sessions/${currentSession.value.id}/messages/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${userStore.token}` },
      body: JSON.stringify({ content }),
      signal: abortController.signal,
    })
    if (!response.ok) throw new Error(`HTTP ${response.status}`)

    const reader = response.body!.getReader()
    const decoder = new TextDecoder()
    let buffer = '', pendingRefs = false

    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const lines = buffer.split('\n')
      buffer = lines.pop() ?? ''
      for (const line of lines) {
        if (line.trim() === 'event: references') { pendingRefs = true; continue }
        if (pendingRefs && line.startsWith('data: ')) {
          try { messages.value[streamingIdx].references = JSON.parse(line.slice(6)) } catch {}
          pendingRefs = false; continue
        }
        if (line.startsWith('data: ')) {
          const data = line.slice(6)
          if (data === '[DONE]') break
          try {
            const token = JSON.parse(data).choices?.[0]?.delta?.content ?? ''
            messages.value[streamingIdx].content += token
            scrollToBottom()
          } catch {}
        }
      }
    }

    if (isFirstMessage && paper.value) {
      const res = await GetSessions(paper.value.id)
      sessions.value = res.sessions
      currentSession.value = sessions.value.find(s => s.id === currentSession.value!.id) ?? currentSession.value
    }
    scrollToBottom()
  } catch (e: any) {
    if (e?.name !== 'AbortError') {
      ElMessage.error('发送失败，请重试')
      messages.value.pop(); messages.value.pop()
    }
  } finally {
    sending.value = false; abortController = null
  }
}

function handleKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendMessage() }
}

function toggleRefs(msgId: number) {
  expandedRefs.value[msgId] = !expandedRefs.value[msgId]
}

function scrollToBottom() {
  nextTick(() => messagesEndRef.value?.scrollIntoView({ behavior: 'smooth' }))
}
</script>

<template>
  <div class="reader-layout">
    <!-- 左侧：PDF canvas 渲染 -->
    <div class="pdf-panel">
      <div class="panel-header">
        <el-button text :icon="ArrowLeft" @click="router.push({ name: 'PaperList' })">返回列表</el-button>
        <span class="paper-name">{{ paper?.filename }}</span>
      </div>

      <div class="pdf-scroll" ref="pdfScrollContainer" v-loading="pdfLoading">
        <template v-if="pdfDoc">
          <div
            v-for="pageNum in totalPages"
            :key="pageNum"
            :id="`pdf-page-${pageNum}`"
            class="pdf-page-wrapper"
          >
            <div class="pdf-page-inner">
              <canvas :ref="el => el && canvasMap.set(pageNum, el as HTMLCanvasElement)" />
              <div
                class="text-layer"
                :ref="el => el && textLayerMap.set(pageNum, el as HTMLElement)"
              />
            </div>
            <div class="page-label">{{ pageNum }} / {{ totalPages }}</div>
          </div>
        </template>
        <el-empty v-else-if="!pdfLoading" description="等待 PDF 加载…" />
      </div>
    </div>

    <!-- 右侧：对话区 -->
    <div class="chat-panel">
      <!-- Session 列表 -->
      <div class="session-bar">
        <el-button size="small" type="primary" :icon="Plus" @click="createNewSession">新对话</el-button>
        <div class="session-list">
          <div
            v-for="s in sessions" :key="s.id"
            class="session-item" :class="{ active: currentSession?.id === s.id }"
            @click="selectSession(s)"
          >
            <el-icon><ChatDotRound /></el-icon>
            <span class="session-title">{{ s.title }}</span>
            <el-button text size="small" :icon="Delete" @click.stop="deleteSession(s)" class="session-delete" />
          </div>
        </div>
      </div>

      <!-- 消息区 -->
      <div class="messages-area" v-loading="loadingMessages" @click="handleCitationClick">
        <div v-if="!currentSession" class="empty-tip">
          <el-empty description="点击「新对话」开始提问" />
        </div>

        <template v-else>
          <div v-for="msg in messages" :key="msg.id" class="message-wrapper" :class="msg.role">
            <div class="bubble">
              <!-- eslint-disable-next-line vue/no-v-html -->
              <div class="content" v-html="renderContent(msg)" />

              <template v-if="msg.role === 'assistant' && msg.references?.length">
                <div class="ref-toggle" @click="toggleRefs(msg.id)">
                  📎 {{ expandedRefs[msg.id] ? '收起' : '查看' }}参考片段 ({{ msg.references.length }})
                </div>
                <div v-if="expandedRefs[msg.id]" class="refs">
                  <div
                    v-for="(ref, idx) in msg.references" :key="idx"
                    :id="`ref-${msg.id}-${idx}`"
                    class="ref-item"
                    :class="{ highlighted: highlightedRef === `${msg.id}-${idx}` }"
                    @click="jumpToRef(msg.id, idx)"
                  >
                    <span class="ref-num">[{{ idx + 1 }}]</span>
                    <span class="ref-page">第 {{ ref.page }} 页</span>
                    <p class="ref-text">{{ ref.text }}</p>
                  </div>
                </div>
              </template>
            </div>
          </div>

          <div v-if="sending" class="message-wrapper assistant">
            <div class="bubble typing">
              <el-icon class="spin"><Loading /></el-icon> 思考中…
            </div>
          </div>

          <div ref="messagesEndRef" />
        </template>
      </div>

      <!-- 输入区 -->
      <div class="input-area">
        <el-input
          v-model="inputText" type="textarea" :rows="3"
          placeholder="输入问题，按 Enter 发送，Shift+Enter 换行"
          :disabled="sending" @keydown="handleKeydown" resize="none"
        />
        <el-button type="primary" :loading="sending" :disabled="!inputText.trim()" @click="sendMessage" class="send-btn">发送</el-button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.reader-layout {
  display: flex;
  height: calc(100vh - 60px);
  overflow: hidden;
}

/* ── 左侧 PDF ──────────────────────────────────────────────── */
.pdf-panel {
  flex: 1;
  display: flex;
  flex-direction: column;
  border-right: 1px solid #e4e7ed;
  min-width: 0;
}
.panel-header {
  display: flex;
  align-items: center;
  padding: 8px 12px;
  border-bottom: 1px solid #e4e7ed;
  gap: 8px;
  flex-shrink: 0;
}
.paper-name {
  font-weight: 600;
  font-size: 14px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 可滚动 PDF 容器 */
.pdf-scroll {
  flex: 1;
  overflow-y: auto;
  background: #525659;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 12px 8px;
}
.pdf-page-wrapper {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
}
.pdf-page-inner {
  position: relative;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.5);
  background: #fff;
  line-height: 0; /* 避免 canvas 下方出现空白 */
}
.pdf-page-inner canvas {
  display: block;
}
.page-label {
  font-size: 11px;
  color: #ccc;
}

/* 文字层 */
.text-layer {
  position: absolute;
  top: 0;
  left: 0;
  overflow: hidden;
  line-height: 1;
  pointer-events: none;
}
.text-layer :deep(span) {
  color: transparent;
  position: absolute;
  white-space: pre;
  cursor: text;
  transform-origin: 0% 0%;
  pointer-events: auto;
}
.text-layer :deep(br) {
  display: none;
}
/* 高亮覆盖层：插入 pdf-page-inner 内，z-index 高于 canvas */
.pdf-hl-box {
  position: absolute;
  z-index: 10;
  pointer-events: none;
}

/* ── 右侧对话 ────────────────────────────────────────────── */
.chat-panel {
  width: 420px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
}

/* Session 栏 */
.session-bar {
  padding: 8px 12px;
  border-bottom: 1px solid #e4e7ed;
  display: flex;
  align-items: flex-start;
  gap: 8px;
}
.session-list {
  flex: 1;
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  max-height: 80px;
  overflow-y: auto;
}
.session-item {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border-radius: 12px;
  cursor: pointer;
  font-size: 13px;
  border: 1px solid #dcdfe6;
  white-space: nowrap;
  transition: background 0.2s;
}
.session-item.active { background: #ecf5ff; border-color: #409eff; color: #409eff; }
.session-title { max-width: 80px; overflow: hidden; text-overflow: ellipsis; }
.session-delete { padding: 0; height: auto; }

/* 消息区 */
.messages-area {
  flex: 1;
  overflow-y: auto;
  padding: 16px 12px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.empty-tip { flex: 1; display: flex; align-items: center; justify-content: center; }
.message-wrapper { display: flex; }
.message-wrapper.user { justify-content: flex-end; }
.message-wrapper.assistant { justify-content: flex-start; }
.bubble {
  max-width: 85%;
  padding: 10px 14px;
  border-radius: 12px;
  font-size: 14px;
  line-height: 1.6;
  word-break: break-word;
}
.message-wrapper.user .bubble { background: #409eff; color: #fff; border-bottom-right-radius: 2px; }
.message-wrapper.assistant .bubble { background: #f4f4f5; color: #303133; border-bottom-left-radius: 2px; }
.typing { display: flex; align-items: center; gap: 6px; color: #909399; }

/* 行内引用链接 */
:deep(.citation-link) {
  color: #409eff;
  font-weight: 600;
  cursor: pointer;
  text-decoration: underline;
  text-underline-offset: 2px;
  user-select: none;
  transition: color 0.15s;
}
:deep(.citation-link:hover) { color: #66b1ff; }

/* 参考片段 */
.ref-toggle {
  margin-top: 8px;
  font-size: 12px;
  color: #409eff;
  cursor: pointer;
  user-select: none;
}
.refs { margin-top: 6px; border-top: 1px solid #dcdfe6; padding-top: 6px; display: flex; flex-direction: column; gap: 6px; }
.ref-item {
  font-size: 12px;
  background: #fff;
  border: 1px solid #dcdfe6;
  border-radius: 6px;
  padding: 6px 8px;
  cursor: pointer;
  transition: border-color 0.2s, background 0.2s;
}
.ref-item:hover { border-color: #a0cfff; background: #f5f9ff; }
.ref-item.highlighted { border-color: #409eff; background: #ecf5ff; box-shadow: 0 0 0 2px rgba(64,158,255,0.15); }
.ref-num { font-weight: bold; color: #409eff; margin-right: 4px; }
.ref-page { color: #909399; font-size: 11px; margin-right: 4px; }
.ref-text { margin: 4px 0 0; color: #606266; line-height: 1.5; white-space: pre-wrap; }

/* 输入区 */
.input-area {
  padding: 12px;
  border-top: 1px solid #e4e7ed;
  display: flex;
  flex-direction: column;
  gap: 8px;
  flex-shrink: 0;
}
.send-btn { align-self: flex-end; }
</style>
