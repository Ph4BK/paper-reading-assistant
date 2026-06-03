import instance from "@/request/http";
import loginInstance from "@/request/http_login"

//一般情况下，接口类型会放到一个文件
// 下面两个TS接口，表示要传的参数
interface ReqLogin {
    username: string
    password: string
}
interface ResLogin {
    access_token: string
}

interface ReqRegister {
    username: string
    email: string
    first_name: string
    last_name: string
    password: string
}


// Res是返回的参数，T是泛型，需要自己定义，返回对数统一管理***
type Res<T> = Promise<ItypeAPI<T>>;
// 一般情况下响应数据返回的这三个参数，
// 但不排除后端返回其它的可能性，
interface ItypeAPI<T> {
    success: string | null // 返回状态码的信息，如请求成功等;
    result: T,//请求的数据，用泛型
    msg: string | null // 返回状态码的信息，如请求成功等
    message:string
    code: number //返回后端自定义的200，404，500这种状态码
    user: User
    users: User[]
    total_users: number
    total_pages: number
}

interface User {
    id: number
    username: string
    email: string
    first_name: string
    last_name: string
    is_active: boolean
    is_superuser: boolean
}

interface UserList {
    total: number
    users: User[]
}

interface LLMRequest {
    prompt: string
}

interface LLMResponse {
    response: string
}

//测试hello api
export const TestHello = (): Res<null> =>
    instance.get('/api/hello');

//登录 api
export const LoginApi = (data: ReqLogin): Promise<ResLogin> =>
    loginInstance.post('/api/token', data);

//注册 api
export const RegisterApi = (data: ReqRegister): Promise<User> =>
    instance.post('/api/users/', data);

//登出 api
export const LogoutApi = (): Res<null> =>
    instance.get('/api/logout');

//根据username查询用户信息api  get
export const GetUserInfoByUserName = (params: { userName: string }): Promise<User> =>
    instance.get(`/api/users/name/${params.userName}`);

export const GetUserInfoList = (params: { skip: number, limit: number }): Promise<UserList> =>
    instance.get(`/api/users/`, {params});

export const DeleteUser = (userId: number): Promise<void> =>
    instance.delete(`/api/users/${userId}`);

export const SetUserActive = (userId: number, isActive: boolean): Promise<User> =>
    instance.patch(`/api/users/${userId}/active`, null, {params: {is_active: isActive}});

export const ChatWithLLM = (data: LLMRequest): Promise<LLMResponse> =>
    instance.post(`/api/chat`, data);

// ── 论文管理 ─────────────────────────────────────────────────────────────────

export interface Paper {
    id: number
    user_id: number
    filename: string
    file_path: string
    status: 'pending' | 'processing' | 'ready' | 'error'
    created_at: string
}

export interface PaperList {
    total: number
    papers: Paper[]
}

export const UploadPaper = (file: File): Promise<Paper> => {
    const form = new FormData()
    form.append('file', file)
    return instance.post('/api/papers/upload', form, {
        headers: {'Content-Type': 'multipart/form-data'},
    })
}

export const GetPapers = (): Promise<PaperList> =>
    instance.get('/api/papers/')

export const DeletePaper = (paperId: number): Promise<void> =>
    instance.delete(`/api/papers/${paperId}`)

// ── 对话 Session ─────────────────────────────────────────────────────────────

export interface ChatSession {
    id: number
    paper_id: number
    title: string
    created_at: string
}

export interface SessionList {
    sessions: ChatSession[]
}

export const CreateSession = (paperId: number, title = '新对话'): Promise<ChatSession> =>
    instance.post(`/api/papers/${paperId}/sessions`, {title})

export const GetSessions = (paperId: number): Promise<SessionList> =>
    instance.get(`/api/papers/${paperId}/sessions`)

export const DeleteSession = (sessionId: number): Promise<void> =>
    instance.delete(`/api/sessions/${sessionId}`)

// ── 消息 ─────────────────────────────────────────────────────────────────────

export interface Reference {
    text: string
    page: number
    chunk_idx: number
    relevance_score: number | null
}

export interface ChatMessageItem {
    id: number
    role: 'user' | 'assistant'
    content: string
    references: Reference[] | null
    created_at: string
}

export interface MessageList {
    messages: ChatMessageItem[]
}

export const SendMessage = (sessionId: number, content: string): Promise<ChatMessageItem> =>
    instance.post(`/api/sessions/${sessionId}/messages`, {content})

export const GetMessages = (sessionId: number): Promise<MessageList> =>
    instance.get(`/api/sessions/${sessionId}/messages`)