import type { LucideIcon } from 'lucide-react'
import {
    Activity,
    Briefcase,
    FileText,
    Flame,
    Globe2,
    LayoutDashboard,
    MessageSquare,
    Network,
    Settings,
    TrendingUp,
    Wallet,
} from 'lucide-react'

export interface SidebarNavItem {
    path: string
    icon: LucideIcon
    label: string
}

export const navItems: SidebarNavItem[] = [
    { path: '/', icon: LayoutDashboard, label: '控制台' },
    { path: '/macro', icon: Globe2, label: '宏观数据' },
    { path: '/forecast', icon: Network, label: '多模型预测' },
    { path: '/analysis', icon: Activity, label: '智能分析' },
    { path: '/reports', icon: FileText, label: '历史报告' },
    { path: '/portfolio', icon: Briefcase, label: '自选 & 定时' },
    { path: '/tracking-board', icon: Wallet, label: '跟踪看板' },
    { path: '/xu', icon: TrendingUp, label: '徐老师选股' },
    { path: '/limit-up', icon: Flame, label: '涨停统计' },
    { path: '/feedback', icon: MessageSquare, label: '反馈留言' },
    { path: '/settings', icon: Settings, label: '设置' },
]
