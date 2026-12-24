import { broadcastResponseToMainFrame } from '@azure/msal-browser/redirect-bridge'

// MSAL v5 的彈出視窗不會被主頁面直接讀網址，要由回呼頁主動把授權碼傳回去；
// 這頁只載入這一小段，不載入整個 App
await broadcastResponseToMainFrame()
