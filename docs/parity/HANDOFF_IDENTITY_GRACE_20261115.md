# 身份核验宽限与成功通知：业务侧待核验

## 现象与证据

假数据运行 `tests/test_pdd_shop_avatar_integration.py::IdentityAdmissionTests` 时，原 fixture 指定的方法名已经不存在，两个用例会在构造时报错。已仅将 fixture 方法名改为 `runTest` 以恢复测试执行，未改变断言；隔离验证中 `test_only_fresh_verified_identity_triggers_lookup` 通过，`test_unverified_or_stale_identity_never_triggers_lookup` 在其“本次未核验”断言处失败：拼多多头像探针被调用。

代码路径为 `ui/native_reception.py::_probe_account_identity`：当本次结果 `identity.verified` 不是 `True`，非试运行场景的第一次失败进入宽限，可能保留上一次 `account_states[sid] == 'verified'`；随后依当前保存状态而不是本次结果调用 `fleet.identity_probe_verified`、标签或头像探针。这里的“可被调用”已由假数据复现；不等于已经证明真实平台出现错误回复、账号串用或数据泄露。

## 交接与验收建议

由负责接待与身份语义的协作方确认：连接状态的瞬时失败宽限，与本次探针成功的通知/授权条件是否应分别表达。应保留已有两次失败才降级的产品语义及试运行严格核验，并覆盖真实成功、首次失败、连续失败、回调迟到、账号不匹配和恢复等情形。任何修改不得把历史状态或空信息伪装成本次身份核验成功。

该问题本轮没有修改业务代码，也没有删除或削弱现有测试。假数据结果不代表真实平台已验证；相关失败测试不能作为通过证据。

## 同地址换页的试运行状态待核验

源码审查发现 `_pilot_location_observed` 的导航中断判断主要比较 URL；弹窗提升为主页面时，页面对象可能变化而 URL 相同。抖音试运行授权的 `binding_valid` 会借助 `_owned_stamp` 比较页面对象并拒绝旧授权，但接待状态是否及时更新、是否能恢复接收及实际发送结果尚未验证。头像侧的页面来源修复不改变该导航与接待逻辑，不能作为全店自动回复恢复的证据。建议业务侧以假页面重入和授权测试先核验，再按需做真实受控验收。
