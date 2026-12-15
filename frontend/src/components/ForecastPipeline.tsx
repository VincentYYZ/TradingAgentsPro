import { useState } from 'react'
import { ArrowRight, Check, Database, GitMerge, Network, ShieldCheck, SlidersHorizontal } from 'lucide-react'
import type { ForecastDashboard } from '@/types/forecast'
import { MODEL_META, modelName, number, percent } from '@/utils/forecast'

const STAGES = [
    { title: '历史数据库', subtitle: '统一行情口径', icon: Database },
    { title: '特征工程', subtitle: '构造因果特征', icon: SlidersHorizontal },
    { title: '独立模型', subtitle: '三路预测对照', icon: Network },
    { title: '模型融合', subtitle: '统一期限与权重', icon: GitMerge },
    { title: '滚动验证', subtitle: '检查样本外表现', icon: ShieldCheck },
]

export default function ForecastPipeline({ data }: { data: ForecastDashboard }) {
    const [active, setActive] = useState(2)
    const { summary } = data
    const total = data.symbols.reduce((sum, stock) => sum + stock.observed_bars, 0)
    const horizon = summary.dataset.horizon
    const metrics = summary.metrics.test
    const beaten = metrics?.ensemble && metrics?.zero
        ? metrics.ensemble.rmse_log_return < metrics.zero.rmse_log_return : null
    return (
        <section className="forecast-panel forecast-pipeline" aria-labelledby="pipeline-heading">
            <div className="forecast-section-heading">
                <div>
                    <span className="forecast-eyebrow">THE RESEARCH PIPELINE</span>
                    <h2 id="pipeline-heading">一次预测，五个可追溯的阶段</h2>
                </div>
                <span className="forecast-badge"><Check size={13} />已完成实验回放</span>
            </div>
            <div className="forecast-stages" role="tablist" aria-label="预测构建阶段">
                {STAGES.map((stage, index) => {
                    const Icon = stage.icon
                    return (
                        <button
                            key={stage.title} type="button" role="tab" aria-selected={active === index}
                            id={`forecast-stage-${index}`} aria-controls="forecast-stage-detail"
                            className={`forecast-stage ${active === index ? 'is-active' : ''}`}
                            onClick={() => setActive(index)}
                        >
                            <span className="forecast-stage-top"><span>0{index + 1}</span><Check size={13} /></span>
                            <span className="forecast-stage-icon"><Icon size={21} strokeWidth={1.7} /></span>
                            <strong>{stage.title}</strong>
                            <span className="forecast-stage-subtitle">{index === 2 ? `${summary.config.models.length} 路独立模型` : stage.subtitle}</span>
                            {index < STAGES.length - 1 && <ArrowRight className="forecast-stage-arrow" size={17} />}
                        </button>
                    )
                })}
            </div>
            <div className="forecast-stage-detail" id="forecast-stage-detail" role="tabpanel" aria-labelledby={`forecast-stage-${active}`}>
                <div className="forecast-stage-description">
                    <span className="forecast-eyebrow">STAGE 0{active + 1} / {STAGES[active].title}</span>
                    <h3>{[
                        '先保证数据可比，再讨论模型能力。',
                        '只使用预测时点之前已知的信息。',
                        '先独立预测，不让模型“互相抄答案”。',
                        '同一个时点、同一个期限，再进行融合。',
                        '不以好看的曲线代替严格的评估。',
                    ][active]}</h3>
                    <p>{[
                        '前复权日线与真实交易日历对齐。停牌与缺失保留为空，不前向填充，也不补造上市前数据。',
                        `${summary.dataset.context} 个交易日历史输入，预测未来 ${horizon} 日对数收益。特征构造、缺失值处理和标准化遵循时间顺序。`,
                        'Kronos 与 Chronos 使用预训练权重零样本推理；LightGBM 仅使用历史多因子独立训练。EXAONE Finance 尚未接入。',
                        '各模型输出转换为同期限对数收益，再按实验记录的固定权重融合。点预测融合不等于获得可靠的风险分位数或上涨概率。',
                        `每 ${summary.config.refit_every} 个预测日期滚动重训监督模型，训练标签终点严格早于重训起点。验证标签跨越测试边界的样本被剔除。`,
                    ][active]}</p>
                    <span className="forecast-note">状态来自已保存的实验文件，不是实时任务进度。</span>
                </div>
                <div className="forecast-stage-evidence">
                    {active === 0 && (
                        <>
                            <div className="forecast-evidence-title"><Database size={15} />已验证的数据快照</div>
                            <div className="forecast-fact-grid">
                                <div><span>有效日线</span><strong>{number(total, 0)} <small>条</small></strong></div>
                                <div><span>研究股票</span><strong>{data.symbols.length} <small>只</small></strong></div>
                                <div><span>价格口径</span><strong>前复权 <small>QFQ</small></strong></div>
                                <div><span>成交量 / 金额</span><strong>股 <small>/ 人民币元</small></strong></div>
                            </div>
                            <div className="forecast-inline-symbols">{data.symbols.map(stock => <span key={stock.symbol}>{stock.name}<small>{stock.observed_bars} 条</small></span>)}</div>
                        </>
                    )}
                    {active === 1 && (
                        <>
                            <div className="forecast-evidence-title"><SlidersHorizontal size={15} />{summary.dataset.feature_count} 个特征 · {number(summary.dataset.labeled_rows, 0)} 条成熟标签</div>
                            <div className="forecast-feature-tags">{['历史收益 1 / 5 / 10 / 20 / 60 日', '均线偏离 · 波动率', 'RSI · MACD · ATR', '成交量 · 成交额 · 换手率', '沪深300 · 科创50 · 关联股'].map(label => <span key={label}>{label}</span>)}</div>
                            <code className="forecast-formula">y(t, {horizon}) = ln[ P(t+{horizon}) / P(t) ]</code>
                        </>
                    )}
                    {active === 2 && (
                        <div className="forecast-model-lanes">
                            {summary.config.models.map(model => (
                                <div key={model} className="forecast-model-lane">
                                    <span className="forecast-model-dot" style={{ background: MODEL_META[model]?.color }} />
                                    <div><strong>{modelName(model)}</strong><span>{MODEL_META[model]?.description ?? '独立预测模型'}</span></div>
                                    <span className="forecast-mini-status">已完成</span>
                                </div>
                            ))}
                            <div className="forecast-model-lane is-planned">
                                <span className="forecast-model-dot" />
                                <div><strong>EXAONE Finance</strong><span>金融时序独立对照 · 预留扩展</span></div>
                                <span className="forecast-mini-status is-muted">待接入</span>
                            </div>
                        </div>
                    )}
                    {active === 3 && (
                        <>
                            <div className="forecast-evidence-title"><GitMerge size={15} />{summary.weight_mode === 'equal' ? '等权集成基线' : '已冻结的实验权重'}</div>
                            <div className="forecast-weight-bar">{Object.entries(summary.weights).map(([model, weight]) => <span key={model} style={{ flex: weight, background: MODEL_META[model]?.color }} />)}</div>
                            <div className="forecast-weight-labels">{Object.entries(summary.weights).map(([model, weight]) => <div key={model}><span>{modelName(model)}</span><strong>{percent(weight, 1)}</strong></div>)}</div>
                            <p className="forecast-note">输出：未来 {horizon} 日预测收益与终点价格。上涨概率仍为“未校准”，不按模型投票数推算。</p>
                        </>
                    )}
                    {active === 4 && (
                        <>
                            <div className="forecast-evidence-title"><ShieldCheck size={15} />测试集检验，不用测试分数重新选权重</div>
                            <div className="forecast-fact-grid">
                                <div><span>训练重拟合间隔</span><strong>{summary.config.refit_every} <small>个起点</small></strong></div>
                                <div><span>交易成本情景</span><strong>{summary.config.cost_bps_per_side} <small>bps / 单边</small></strong></div>
                            </div>
                            <div className={`forecast-inline-notice ${beaten ? 'is-positive' : ''}`}>
                                {beaten === null ? '当前实验尚无可比测试指标。' : beaten ? '此测试段集成 RMSE 低于零收益参照，仍需更大样本验证。' : '此测试段集成未超越零收益参照，暂不作为交易信号。'}
                            </div>
                        </>
                    )}
                </div>
            </div>
        </section>
    )
}
