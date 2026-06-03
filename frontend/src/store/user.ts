import {defineStore} from "pinia";

export const useUserstore = defineStore(
    'user',
    {
        state() {
            return {
                userName: 'userName',
                token: 'token',
                isSuperuser: false,
            }
        }
    }
)
