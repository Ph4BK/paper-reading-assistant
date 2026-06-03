<script setup lang="ts">
import {
  ChatDotRound,
  Document,
  Menu as IconMenu,
  Setting,
} from '@element-plus/icons-vue'
import {useRouter} from 'vue-router'
const router = useRouter()

function change(key: string, keyPath: string[]) {
  console.log(key)
}
</script>

<template>
  <el-menu
      default-active="1"
      class="el-menu-vertical-demo"
      :router=true
  >
    <el-menu-item index="/index/">
      <el-icon>
        <icon-menu/>
      </el-icon>
      <span>个人信息</span>
    </el-menu-item>
    <el-menu-item index="/index/checkUserInfo">
      <el-icon>
        <document/>
      </el-icon>
      <span>所有用户</span>
    </el-menu-item>
    <el-menu-item index="/index/addUser">
      <el-icon>
        <setting/>
      </el-icon>
      <span>添加用户</span>
    </el-menu-item>
    <el-menu-item index="/index/chat">
      <el-icon>
        <ChatDotRound/>
      </el-icon>
      <span>聊天</span>
    </el-menu-item>
    <el-menu-item index="/index/reader">
      <el-icon>
        <document/>
      </el-icon>
      <span>论文阅读</span>
    </el-menu-item>
  </el-menu>
</template>

<style scoped>
</style>