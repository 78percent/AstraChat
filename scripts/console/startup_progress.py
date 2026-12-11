"""Four UI stages projected from supervisor facts, never an elapsed-time animation."""
STEPS = (
    ('docker', '准备 Docker', '正在启动 Docker Desktop', 'Docker 已就绪'),
    ('astrbot', '启动回复服务', '正在加载机器人服务', '回复服务已启动'),
    ('wechat_login', '检查微信登录', '正在连接微信账号', '微信账号已确认'),
    ('verify_heartbeat', '连接微信监听', '正在确认监听与心跳', '微信监听已连接'),
)

def startup_steps(state, stage, connected=False):
    reason = state.get('reason')
    index = next((i for i, item in enumerate(STEPS) if item[0] == reason), None)
    if stage == 'waiting_for_wechat':
        index = 2
    elif stage in ('degraded', 'reconnecting'):
        index = 3
    elif index is None:
        saved = state.get('startup_step')
        index = saved if type(saved) is int and 0 <= saved < len(STEPS) else None
    failed = stage in ('failed', 'stop_failed')
    inactive = stage in ('unknown', 'stopped', 'stopping')
    result = []
    for i, (key, title, pending, done) in enumerate(STEPS):
        status = ('done' if connected else 'pending' if inactive or index is None
                  else 'done' if i < index else 'failed' if i == index and failed
                  else 'active' if i == index else 'pending')
        message = done if status == 'done' else pending if status == 'active' else ''
        if status == 'failed':
            message = '此阶段未完成，请查看运行状态'
        result.append({'id': key, 'title': title, 'state': status, 'message': message})
    return result
