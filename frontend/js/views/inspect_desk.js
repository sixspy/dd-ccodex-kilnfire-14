import { api } from "../api.js";
const { ref, onMounted, defineComponent } = Vue;

const INSPECT_LOCK_KEY = "检选落级互斥";

export function createInspectDesk() {
  return defineComponent({
    name: "InspectDesk",
    setup() {
      const items = ref([]);
      const shadow = ref([]);
      const traces = ref([]);
      const formalCount = ref(0);
      const contentionCount = ref(0);
      const form = ref({ firing_id: 1, grade: "优等", qty: 10, note: "", mode: "formal" });
      const msg = ref("");
      async function load() {
        const res = await api("/api/inspect");
        items.value = res.formal_lots || res.items || [];
        shadow.value = res.shadow || [];
        traces.value = res.contention_traces || [];
        formalCount.value = res.formal_count ?? items.value.length;
        contentionCount.value = res.contention_count ?? traces.value.length;
      }
      async function submit() {
        msg.value = "";
        try {
          let body = { ...form.value, lock_key: INSPECT_LOCK_KEY };
          if (form.value.mode === "formal") {
            const lock = await api("/api/locks/acquire", {
              method: "POST",
              body: { lock_key: INSPECT_LOCK_KEY, ttl_seconds: 180 },
            });
            // 持锁令牌、代次与正式优级行号同窗；不在页面侧伪造 generation。
            body = { ...body, lock_generation: lock.generation, lock_token: lock.token };
          }
          await api("/api/inspect", { method: "POST", body });
          await load();
        } catch (e) {
          msg.value = e.message;
          await load();
        }
      }
      onMounted(load);
      return { items, shadow, traces, formalCount, contentionCount, form, msg, submit, load, lockKey: INSPECT_LOCK_KEY };
    },
    template: `
    <div class="panel">
      <h3>出窑检选</h3>
      <p class="muted">正式检选须持「{{ lockKey }}」锁并与封存戳对齐；落败方只留争用痕，正式检选位禁写第二笔。</p>
      <div class="row">
        <div><label>窑次ID</label><input type="number" v-model.number="form.firing_id" /></div>
        <div><label>等级</label><select v-model="form.grade"><option>优等</option><option>合格</option><option>次品</option><option>废品</option></select></div>
        <div><label>数量</label><input type="number" v-model.number="form.qty" /></div>
        <div><label>模式</label><select v-model="form.mode"><option value="formal">正式</option><option value="shadow">影子</option></select></div>
        <div><label>&nbsp;</label><button class="primary" @click="submit">登记检选</button></div>
      </div>
      <p class="tag-bad" v-if="msg">{{ msg }}</p>
      <div class="banner">
        正式级 {{ formalCount }} 笔 · 争用痕 {{ contentionCount }} 条
        <span class="muted">（分册对读：争用痕不计入正式级，禁止双成映成单笔假绿）</span>
      </div>
    </div>
    <div class="panel">
      <h3>正式检选册</h3>
      <table>
        <thead><tr><th>ID</th><th>窑次</th><th>等级</th><th>数量</th><th>对齐封存</th><th>操作者</th><th>锁代次</th><th>锁令牌</th></tr></thead>
        <tbody>
          <tr v-for="it in items" :key="it.id">
            <td>{{ it.id }}</td><td>{{ it.run_no }}</td><td>{{ it.grade }}</td><td>{{ it.qty }}</td>
            <td :class="it.aligned_seal ? 'tag-ok' : 'tag-bad'">{{ it.aligned_seal ? '是' : '否' }}</td>
            <td>{{ it.operator }}</td>
            <td>{{ it.lock_generation ?? '—' }}</td>
            <td class="muted">{{ it.lock_token || '—' }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="panel">
      <h3>检选争用痕</h3>
      <table>
        <thead><tr><th>ID</th><th>锁键</th><th>操作者</th><th>结果</th><th>预行号</th><th>备注</th><th>时间</th></tr></thead>
        <tbody>
          <tr v-for="t in traces" :key="t.id">
            <td>{{ t.id }}</td><td>{{ t.lock_key }}</td><td>{{ t.actor }}</td>
            <td :class="t.result === 'won' ? 'tag-ok' : 'tag-bad'">{{ t.result }}</td>
            <td>{{ t.attempted_lot_id ?? '—' }}</td>
            <td class="muted">{{ t.note }}</td><td class="muted">{{ t.created_at }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="panel">
      <h3>影子检选意图</h3>
      <table>
        <thead><tr><th>ID</th><th>窑次</th><th>状态</th><th>时间</th></tr></thead>
        <tbody>
          <tr v-for="s in shadow" :key="s.id">
            <td>{{ s.id }}</td><td>{{ s.firing_id }}</td><td>{{ s.status }}</td><td class="muted">{{ s.created_at }}</td>
          </tr>
        </tbody>
      </table>
    </div>`,
  });
}
