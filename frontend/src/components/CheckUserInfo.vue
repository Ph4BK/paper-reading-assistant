<script setup lang="ts">
import {onBeforeMount, ref} from "vue";
import {GetUserInfoList, DeleteUser, SetUserActive} from "@/request/api";
import {useRouter} from "vue-router";
import {ElMessage, ElMessageBox} from "element-plus";
import {useUserstore} from "@/store/user";

interface User {
  id: number
  userName: string
  first_name: string
  last_name: string
  email: string
  is_active: boolean
}

const tableData = ref<User[]>([]);
const currentPage = ref(1);
const pageSize = ref(10);
const total = ref(0);

const router = useRouter()
const userStore = useUserstore()

const fetchData = async () => {
  let res = await GetUserInfoList({
    skip: (currentPage.value - 1) * pageSize.value,
    limit: pageSize.value,
  })
  tableData.value = res.users.map(item => ({
    id: item.id,
    userName: item.username,
    first_name: item.first_name,
    last_name: item.last_name,
    email: item.email,
    is_active: item.is_active,
  }));
  total.value = res.total
};

onBeforeMount(fetchData)

const handleCurrentChange = (newPage: number) => {
  currentPage.value = newPage;
  fetchData();
};

const handleClick = (username: string) => {
  router.push({name: 'checkUserDetail', params: {username}})
};

const handleDelete = async (user: User) => {
  await ElMessageBox.confirm(
    `确认删除用户「${user.userName}」？此操作不可撤销。`,
    '删除确认',
    {confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning'}
  )
  try {
    await DeleteUser(user.id)
    ElMessage.success('删除成功')
    await fetchData()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail ?? '删除失败')
  }
}

const handleToggleActive = async (user: User) => {
  const action = user.is_active ? '封号' : '解封'
  await ElMessageBox.confirm(
    `确认${action}用户「${user.userName}」？`,
    `${action}确认`,
    {confirmButtonText: action, cancelButtonText: '取消', type: 'warning'}
  )
  try {
    await SetUserActive(user.id, !user.is_active)
    ElMessage.success(`${action}成功`)
    await fetchData()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail ?? `${action}失败`)
  }
}
</script>

<template>
  <el-row>
    <el-col :span="24">
      <el-table :data="tableData" stripe style="width: 100%">
        <el-table-column prop="userName" label="用户名" width="160"/>
        <el-table-column prop="first_name" label="姓" width="120"/>
        <el-table-column prop="last_name" label="名" width="120"/>
        <el-table-column prop="email" label="邮箱" width="240"/>
        <el-table-column label="状态" width="90">
          <template #default="{row}">
            <el-tag :type="row.is_active ? 'success' : 'danger'">
              {{ row.is_active ? '正常' : '已封号' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column fixed="right" label="操作" min-width="180">
          <template v-slot:default="scope">
            <el-button link type="primary" size="small" @click="handleClick(scope.row.userName)">
              详情
            </el-button>
            <template v-if="userStore.isSuperuser">
              <el-button link size="small"
                :type="scope.row.is_active ? 'warning' : 'success'"
                @click="handleToggleActive(scope.row)">
                {{ scope.row.is_active ? '封号' : '解封' }}
              </el-button>
              <el-button link type="danger" size="small" @click="handleDelete(scope.row)">
                删除
              </el-button>
            </template>
          </template>
        </el-table-column>
      </el-table>
    </el-col>
  </el-row>

  <el-pagination
      @current-change="handleCurrentChange"
      :current-page="currentPage"
      :page-size="pageSize"
      layout="prev, pager, next"
      :total="total"
  />
</template>

<style scoped>
</style>
