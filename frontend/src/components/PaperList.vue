<script setup lang="ts">
import {ref, onMounted} from 'vue'
import {useRouter} from 'vue-router'
import {ElMessage, ElMessageBox} from 'element-plus'
import {UploadFilled, Reading, Delete} from '@element-plus/icons-vue'
import {GetPapers, UploadPaper, DeletePaper} from '@/request/api'
import type {Paper} from '@/request/api'

const router = useRouter()
const papers = ref<Paper[]>([])
const loading = ref(false)
const uploading = ref(false)

const statusMap: Record<string, {label: string; type: string}> = {
  pending:    {label: '等待处理', type: 'info'},
  processing: {label: '处理中…',  type: 'warning'},
  ready:      {label: '就绪',     type: 'success'},
  error:      {label: '处理失败', type: 'danger'},
}

async function fetchPapers() {
  loading.value = true
  try {
    const res = await GetPapers()
    papers.value = res.papers
  } catch {
    ElMessage.error('加载论文列表失败')
  } finally {
    loading.value = false
  }
}

async function handleUpload(file: File) {
  const allowed = ['.pdf', '.doc', '.docx']
  const ext = file.name.slice(file.name.lastIndexOf('.')).toLowerCase()
  if (!allowed.includes(ext)) {
    ElMessage.error('仅支持 PDF 或 Word 文档')
    return false
  }
  uploading.value = true
  try {
    const paper = await UploadPaper(file)
    papers.value.unshift(paper)
    ElMessage.success('上传成功，正在后台处理…')
    // 每 3 秒轮询一次，直到状态变为 ready 或 error
    const timer = setInterval(async () => {
      await fetchPapers()
      const updated = papers.value.find(p => p.id === paper.id)
      if (updated && updated.status !== 'pending' && updated.status !== 'processing') {
        clearInterval(timer)
      }
    }, 3000)
  } catch {
    ElMessage.error('上传失败，请重试')
  } finally {
    uploading.value = false
  }
  return false // 阻止 el-upload 自动提交
}

async function handleDelete(paper: Paper) {
  await ElMessageBox.confirm(`确认删除《${paper.filename}》？此操作不可撤销。`, '删除确认', {
    confirmButtonText: '删除',
    cancelButtonText: '取消',
    type: 'warning',
  })
  try {
    await DeletePaper(paper.id)
    papers.value = papers.value.filter(p => p.id !== paper.id)
    ElMessage.success('删除成功')
  } catch {
    ElMessage.error('删除失败')
  }
}

function openReader(paper: Paper) {
  if (paper.status !== 'ready') {
    ElMessage.warning('论文尚未处理完毕，请稍候')
    return
  }
  router.push({name: 'PaperReader', params: {id: paper.id}})
}

onMounted(fetchPapers)
</script>

<template>
  <div class="paper-list-container">
    <div class="header">
      <h2>我的论文</h2>
      <el-upload
        :before-upload="handleUpload"
        :show-file-list="false"
        accept=".pdf,.doc,.docx"
      >
        <el-button type="primary" :loading="uploading" :icon="UploadFilled">
          上传论文
        </el-button>
      </el-upload>
    </div>

    <el-table :data="papers" v-loading="loading" style="width: 100%">
      <el-table-column prop="filename" label="文件名" min-width="200" />
      <el-table-column label="状态" width="120">
        <template #default="{row}">
          <el-tag :type="statusMap[row.status]?.type ?? 'info'">
            {{ statusMap[row.status]?.label ?? row.status }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="created_at" label="上传时间" width="180">
        <template #default="{row}">
          {{ row.created_at ? new Date(row.created_at).toLocaleString() : '—' }}
        </template>
      </el-table-column>
      <el-table-column label="操作" width="180" fixed="right">
        <template #default="{row}">
          <div class="action-buttons">
            <el-button
              type="primary"
              :icon="Reading"
              size="small"
              :disabled="row.status !== 'ready'"
              @click="openReader(row)"
            >
              阅读
            </el-button>
            <el-button
              type="danger"
              :icon="Delete"
              size="small"
              @click="handleDelete(row)"
            >
              删除
            </el-button>
          </div>
        </template>
      </el-table-column>
    </el-table>

    <el-empty v-if="!loading && papers.length === 0" description="还没有上传任何论文" />
  </div>
</template>

<style scoped>
.paper-list-container {
  padding: 24px;
  max-width: 900px;
}
.header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 20px;
}
.header h2 {
  margin: 0;
  font-size: 20px;
}
.action-buttons {
  display: flex;
  flex-direction: row;
  flex-wrap: nowrap;
  align-items: center;
  gap: 8px;
}
</style>
