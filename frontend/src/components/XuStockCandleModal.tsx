import { useLayoutEffect, useRef } from 'react'
import { X } from 'lucide-react'
import XuStockCandles from '@/components/XuStockCandles'
import XuStockValuation from '@/components/XuStockValuation'

export interface XuStockCandleTarget {
    code: string
    name: string
}

export default function XuStockCandleModal({ target, onClose, onInspect, refreshKey }: {
    target: XuStockCandleTarget
    onClose: () => void
    onInspect: (code: string) => void
    refreshKey?: number
}) {
    const dialogRef = useRef<HTMLDialogElement>(null)

    useLayoutEffect(() => {
        const dialog = dialogRef.current
        if (!dialog) return
        const previousFocus = document.activeElement
        dialog.showModal()
        dialog.querySelector<HTMLButtonElement>('[data-close]')?.focus()
        return () => {
            if (dialog.open) dialog.close()
            if (previousFocus instanceof HTMLElement && previousFocus.isConnected) previousFocus.focus()
        }
    }, [])

    return (
        <dialog ref={dialogRef} aria-labelledby="xu-candle-dialog-title"
            className="w-[calc(100%-2rem)] max-w-5xl max-h-[90vh] overflow-y-auto rounded-2xl bg-white p-4 shadow-xl backdrop:bg-slate-950/60 dark:bg-slate-900"
            onCancel={e => { e.preventDefault(); onClose() }}
            onClick={e => { if (e.target === e.currentTarget) onClose() }}>
            <div className="flex flex-wrap items-center justify-between gap-3 mb-3">
                <h2 id="xu-candle-dialog-title" className="text-lg font-semibold text-slate-900 dark:text-slate-100">
                    {target.name} <span className="font-mono text-sm text-slate-400">{target.code}</span>
                </h2>
                <div className="flex items-center gap-2">
                    <button type="button" className="btn-secondary text-xs" onClick={() => onInspect(target.code)}>个股检查</button>
                    <button type="button" data-close className="btn-secondary flex items-center gap-1 text-xs"
                        onClick={onClose} aria-label="关闭蜡烛图">
                        <X className="w-4 h-4" /> 关闭
                    </button>
                </div>
            </div>
            <XuStockValuation code={target.code} refreshKey={refreshKey} />
            <XuStockCandles code={target.code} refreshKey={refreshKey} />
        </dialog>
    )
}
