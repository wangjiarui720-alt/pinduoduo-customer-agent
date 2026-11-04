from PyQt6.QtWidgets import QFrame, QFormLayout, QVBoxLayout
from qfluentwidgets import BodyLabel, CaptionLabel, ComboBox, DoubleSpinBox, LineEdit, PrimaryPushButton, SpinBox, SubtitleLabel, CheckBox, InfoBar, InfoBarPosition
from core.merchant_policy import DEFAULT_COMPENSATION_POLICY, load_compensation_policy, save_compensation_policy, validate_compensation_policy


class CompensationPolicyUI(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("补偿策略")
        root = QVBoxLayout(self); root.setContentsMargins(32, 26, 32, 26); root.setSpacing(14)
        root.addWidget(SubtitleLabel("补偿策略"))
        root.addWidget(CaptionLabel("只生成补偿建议；退款、赔付必须人工审批，不会自动执行。"))
        form = QFormLayout(); self.shop = LineEdit(); self.shop.setPlaceholderText("输入店铺 ID"); form.addRow("店铺 ID", self.shop)
        self.level = ComboBox(); self.level.addItems(["unknown", "低", "中", "高"]); form.addRow("编辑等级", self.level)
        self.limit = SpinBox(); self.limit.setRange(0, 1000000); self.limit.setSuffix(" 分"); form.addRow("等级上限（分）", self.limit)
        self.percent = DoubleSpinBox(); self.percent.setRange(0, 100); self.percent.setDecimals(1); self.percent.setSuffix(" %"); form.addRow("比例上限", self.percent)
        self.absolute = SpinBox(); self.absolute.setRange(0, 1000000); self.absolute.setSuffix(" 分"); form.addRow("绝对上限", self.absolute)
        self.high_risk = CheckBox("高风险订单禁止补偿"); self.high_risk.setChecked(True); form.addRow("风险限制", self.high_risk)
        self.approval = CheckBox("必须人工审批"); self.approval.setChecked(True); self.approval.setEnabled(False); form.addRow("审批", self.approval)
        root.addLayout(form)
        buttons = QVBoxLayout(); load = PrimaryPushButton("读取店铺策略"); load.clicked.connect(self.load_policy); save = PrimaryPushButton("保存策略"); save.clicked.connect(self.save_policy); buttons.addWidget(load); buttons.addWidget(save); root.addLayout(buttons); root.addStretch(1)

    def load_policy(self):
        if not self.shop.text().strip(): return
        policy = load_compensation_policy(self.shop.text().strip()); self.limit.setValue(int((policy.get("max_by_customer_value") or {}).get(self.level.currentText(), 0))); self.percent.setValue(float(policy.get("max_percent", .1)) * 100); self.absolute.setValue(int(policy.get("absolute_max_cents", 0))); self.high_risk.setChecked(bool(policy.get("high_risk_block", True)))

    def save_policy(self):
        shop = self.shop.text().strip()
        if not shop: return
        policy = load_compensation_policy(shop); limits = dict(policy.get("max_by_customer_value") or DEFAULT_COMPENSATION_POLICY["max_by_customer_value"]); limits[self.level.currentText()] = self.limit.value()
        policy.update({"max_by_customer_value": limits, "max_percent": self.percent.value() / 100, "absolute_max_cents": self.absolute.value(), "high_risk_block": self.high_risk.isChecked(), "require_human_approval": True})
        try:
            save_compensation_policy(shop_id=shop, policy=validate_compensation_policy(policy))
            InfoBar.success("已保存", "补偿策略已保存，仍需人工审批", position=InfoBarPosition.TOP, parent=self)
        except ValueError as exc:
            InfoBar.error("保存失败", str(exc), position=InfoBarPosition.TOP, parent=self)
