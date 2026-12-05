#!/usr/bin/env python3
"""Generates the benchmark projects: `bench-api` (NestJS + TypeORM) and `bench-web` (Vue).

A generic shop, big enough that an agent cannot read everything at a glance
(~100 files) and with conventions of its own that no single file reveals:

  - methods: English verb first (`createOrder`, `getCustomer`, `deleteCoupon`);
    always `get` (never `fetch`/`read`) and `delete` (never `remove`)
  - tables and columns: English snake_case, plural tables, `<entity>_id` foreign keys,
    `created_at` / `updated_at`, booleans `is_*`
  - routes: kebab-case plural (`/order-lines`); files: kebab-case with a suffix per folder
  - a project logger (`AppLogger`), never `console.*`; validated DTOs; queries only in repositories

Usage: python novus_demo.py <dest_dir>   → <dest_dir>/bench-api, <dest_dir>/bench-web (git repos)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

# module (folder), Class, table, route, fields [(column, ts_type, sql_type, validator)]
MODULES = [
    ("customers", "Customer", "customers", "customers", [
        ("name", "string", "varchar(120)", "IsString"), ("email", "string", "varchar(160)", "IsEmail"),
        ("is_active", "boolean", "boolean", "IsBoolean")]),
    ("products", "Product", "products", "products", [
        ("name", "string", "varchar(120)", "IsString"), ("price", "number", "numeric(12,2)", "IsNumber"),
        ("stock", "number", "integer", "IsInt"), ("is_visible", "boolean", "boolean", "IsBoolean")]),
    ("orders", "Order", "orders", "orders", [
        ("customer_id", "number", "integer", "IsInt"), ("total", "number", "numeric(12,2)", "IsNumber"),
        ("status", "string", "varchar(20)", "IsString"), ("is_paid", "boolean", "boolean", "IsBoolean")]),
    ("order-lines", "OrderLine", "order_lines", "order-lines", [
        ("order_id", "number", "integer", "IsInt"), ("product_id", "number", "integer", "IsInt"),
        ("quantity", "number", "integer", "IsInt"), ("unit_price", "number", "numeric(12,2)", "IsNumber")]),
    ("invoices", "Invoice", "invoices", "invoices", [
        ("order_id", "number", "integer", "IsInt"), ("invoice_number", "string", "varchar(30)", "IsString"),
        ("total", "number", "numeric(12,2)", "IsNumber"), ("is_voided", "boolean", "boolean", "IsBoolean")]),
    ("payments", "Payment", "payments", "payments", [
        ("order_id", "number", "integer", "IsInt"), ("amount", "number", "numeric(12,2)", "IsNumber"),
        ("method", "string", "varchar(20)", "IsString"), ("is_approved", "boolean", "boolean", "IsBoolean")]),
    ("shipments", "Shipment", "shipments", "shipments", [
        ("order_id", "number", "integer", "IsInt"), ("carrier", "string", "varchar(60)", "IsString"),
        ("status", "string", "varchar(20)", "IsString"), ("tracking_number", "string", "varchar(60)", "IsString")]),
    ("coupons", "Coupon", "coupons", "coupons", [
        ("code", "string", "varchar(30)", "IsString"), ("percentage", "number", "integer", "IsInt"),
        ("is_active", "boolean", "boolean", "IsBoolean")]),
    ("inventory", "InventoryMovement", "inventory_movements", "inventory", [
        ("product_id", "number", "integer", "IsInt"), ("quantity", "number", "integer", "IsInt"),
        ("reason", "string", "varchar(60)", "IsString")]),
    ("reviews", "Review", "reviews", "reviews", [
        ("product_id", "number", "integer", "IsInt"), ("customer_id", "number", "integer", "IsInt"),
        ("rating", "number", "integer", "IsInt"), ("is_visible", "boolean", "boolean", "IsBoolean")]),
    ("refunds", "Refund", "refunds", "refunds", [
        ("payment_id", "number", "integer", "IsInt"), ("amount", "number", "numeric(12,2)", "IsNumber"),
        ("reason", "string", "varchar(120)", "IsString")]),
]


def camel(column: str) -> str:
    parts = column.split("_")
    return parts[0] + "".join(part.capitalize() for part in parts[1:])


def kebab(class_name: str) -> str:
    out = ""
    for i, ch in enumerate(class_name):
        out += ("-" if ch.isupper() and i else "") + ch.lower()
    return out


def write_file(root: str, relative_path: str, text: str) -> None:
    path = os.path.join(root, relative_path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as file:
        file.write(text.lstrip("\n"))


def plural(class_name: str) -> str:
    if class_name.endswith(("s", "x", "z", "ch", "sh")):
        return class_name + "es"
    if (class_name.endswith("y") and len(class_name) > 1
            and class_name[-2] not in "aeiouAEIOU"):
        return class_name[:-1] + "ies"
    return class_name + "s"


def entity(module, class_name, table, fields) -> str:
    columns = "\n\n".join(
        f"  @Column({{ name: '{c}' }})\n  {camel(c)}!: {t};" for c, t, _sql, _v in fields)
    return f"""
import {{ Column, CreateDateColumn, Entity, PrimaryGeneratedColumn, UpdateDateColumn }} from 'typeorm';

@Entity('{table}')
export class {class_name} {{
  @PrimaryGeneratedColumn()
  id!: number;

{columns}

  @CreateDateColumn({{ name: 'created_at' }})
  createdAt!: Date;

  @UpdateDateColumn({{ name: 'updated_at' }})
  updatedAt!: Date;
}}
"""


def dto(class_name, fields, name, optional) -> str:
    validators = sorted({v for *_x, v in fields} | ({"IsOptional"} if optional else set()))
    properties = "\n\n".join(
        ("  @IsOptional()\n" if optional else "") + f"  @{v}()\n  {camel(c)}{'?' if optional else '!'}: {t};"
        for c, t, _s, v in fields)
    return f"""
import {{ {', '.join(validators)} }} from 'class-validator';

export class {name} {{
{properties}
}}
"""


def repository(module, class_name, table) -> str:
    extra = ""
    if class_name == "Order":
        extra = """
  async countPaidByCustomer(customerId: number): Promise<number> {
    return this.repo.count({ where: { customerId, isPaid: true } });
  }

  async markPaid(id: number): Promise<void> {
    await this.repo.update(id, { isPaid: true, status: 'paid' });
  }
"""
    if class_name == "Shipment":
        extra = """
  async getByOrder(orderId: number): Promise<Shipment | null> {
    return this.repo.findOne({ where: { orderId } });
  }
"""
    return f"""
import {{ Injectable }} from '@nestjs/common';
import {{ InjectRepository }} from '@nestjs/typeorm';
import {{ Repository }} from 'typeorm';
import {{ {class_name} }} from './{kebab(class_name)}.entity';

@Injectable()
export class {plural(class_name)}Repository {{
  constructor(@InjectRepository({class_name}) private readonly repo: Repository<{class_name}>) {{}}

  async create(data: Partial<{class_name}>): Promise<{class_name}> {{
    return this.repo.save(this.repo.create(data));
  }}

  async getById(id: number): Promise<{class_name} | null> {{
    return this.repo.findOne({{ where: {{ id }} }});
  }}

  async list(): Promise<{class_name}[]> {{
    return this.repo.find({{ order: {{ createdAt: 'DESC' }} }});
  }}

  async update(id: number, data: Partial<{class_name}>): Promise<void> {{
    await this.repo.update(id, data);
  }}

  async delete(id: number): Promise<void> {{
    await this.repo.delete(id);
  }}
{extra}}}
"""


def service(module, class_name) -> str:
    plural_name = plural(class_name)
    variable = class_name[0].lower() + class_name[1:]
    imports, constructor_extra, extra = "", "", ""
    if class_name == "Order":
        imports = "import { EventEmitter2 } from '@nestjs/event-emitter';\n"
        constructor_extra = "\n    private readonly events: EventEmitter2,"
        extra = """
  async markOrderPaid(id: number): Promise<void> {
    const order = await this.getOrder(id);
    if (order.isPaid) throw new BadRequestException('The order is already paid');
    await this.ordersRepository.markPaid(id);
    this.logger.info(`Order ${id} marked as paid`);
    this.events.emit('order.paid', { orderId: id, customerId: order.customerId, total: order.total });
  }

  async cancelOrder(id: number): Promise<void> {
    const order = await this.getOrder(id);
    if (order.status === 'shipped') throw new BadRequestException('A shipped order cannot be cancelled');
    await this.ordersRepository.update(id, { status: 'cancelled' });
  }
"""
    if class_name == "Shipment":
        extra = """
  async getOrderShipment(orderId: number): Promise<Shipment> {
    const shipment = await this.shipmentsRepository.getByOrder(orderId);
    if (!shipment) throw new NotFoundException('The order has no shipment');
    return shipment;
  }

  @OnEvent('order.paid')
  async prepareShipmentForPaidOrder(event: { orderId: number }): Promise<void> {
    await this.shipmentsRepository.create({ orderId: event.orderId, status: 'preparing', carrier: 'pending' });
  }
"""
        imports = "import { OnEvent } from '@nestjs/event-emitter';\n"
    if class_name == "Invoice":
        imports = "import { OnEvent } from '@nestjs/event-emitter';\n"
        extra = """
  @OnEvent('order.paid')
  async createInvoiceForOrder(event: { orderId: number; total: number }): Promise<void> {
    const invoiceNumber = `F-${new Date().getFullYear()}-${event.orderId}`;
    await this.invoicesRepository.create({ orderId: event.orderId, invoiceNumber, total: event.total, isVoided: false });
    this.logger.info(`Invoice ${invoiceNumber} created`);
  }
"""
    file_stem = kebab(class_name)
    repository_name = plural_name[0].lower() + plural_name[1:] + "Repository"
    return f"""
import {{ BadRequestException, Injectable, NotFoundException }} from '@nestjs/common';
{imports}import {{ AppLogger }} from '../../common/logger/app-logger';
import {{ {class_name} }} from './{file_stem}.entity';
import {{ {plural_name}Repository }} from './{module}.repository';
import {{ Create{class_name}Dto }} from './dto/create-{file_stem}.dto';
import {{ Update{class_name}Dto }} from './dto/update-{file_stem}.dto';

@Injectable()
export class {plural_name}Service {{
  constructor(
    private readonly {repository_name}: {plural_name}Repository,
    private readonly logger: AppLogger,{constructor_extra}
  ) {{}}

  async create{class_name}(dto: Create{class_name}Dto): Promise<{class_name}> {{
    const {variable} = await this.{repository_name}.create(dto);
    this.logger.info(`{class_name} ${{{variable}.id}} created`);
    return {variable};
  }}

  async get{class_name}(id: number): Promise<{class_name}> {{
    const {variable} = await this.{repository_name}.getById(id);
    if (!{variable}) throw new NotFoundException('{class_name} not found');
    return {variable};
  }}

  async list{plural_name}(): Promise<{class_name}[]> {{
    return this.{repository_name}.list();
  }}

  async update{class_name}(id: number, dto: Update{class_name}Dto): Promise<{class_name}> {{
    await this.get{class_name}(id);
    await this.{repository_name}.update(id, dto);
    return this.get{class_name}(id);
  }}

  async delete{class_name}(id: number): Promise<void> {{
    await this.get{class_name}(id);
    await this.{repository_name}.delete(id);
  }}
{extra}}}
"""


def controller(module, class_name, route) -> str:
    plural_name = plural(class_name)
    file_stem = kebab(class_name)
    service_name = plural_name[0].lower() + plural_name[1:] + "Service"
    extra = ""
    if class_name == "Order":
        extra = f"""
  @Post(':id/pay')
  pay(@Param('id', ParseIntPipe) id: number): Promise<void> {{
    return this.{service_name}.markOrderPaid(id);
  }}

  @Post(':id/cancel')
  cancel(@Param('id', ParseIntPipe) id: number): Promise<void> {{
    return this.{service_name}.cancelOrder(id);
  }}
"""
    return f"""
import {{ Body, Controller, Delete, Get, Param, ParseIntPipe, Patch, Post }} from '@nestjs/common';
import {{ {plural_name}Service }} from './{module}.service';
import {{ {class_name} }} from './{file_stem}.entity';
import {{ Create{class_name}Dto }} from './dto/create-{file_stem}.dto';
import {{ Update{class_name}Dto }} from './dto/update-{file_stem}.dto';

@Controller('{route}')
export class {plural_name}Controller {{
  constructor(private readonly {service_name}: {plural_name}Service) {{}}

  @Post()
  create(@Body() dto: Create{class_name}Dto): Promise<{class_name}> {{
    return this.{service_name}.create{class_name}(dto);
  }}

  @Get()
  list(): Promise<{class_name}[]> {{
    return this.{service_name}.list{plural_name}();
  }}

  @Get(':id')
  get(@Param('id', ParseIntPipe) id: number): Promise<{class_name}> {{
    return this.{service_name}.get{class_name}(id);
  }}

  @Patch(':id')
  update(@Param('id', ParseIntPipe) id: number, @Body() dto: Update{class_name}Dto): Promise<{class_name}> {{
    return this.{service_name}.update{class_name}(id, dto);
  }}

  @Delete(':id')
  delete(@Param('id', ParseIntPipe) id: number): Promise<void> {{
    return this.{service_name}.delete{class_name}(id);
  }}
{extra}}}
"""


def module(module_name, class_name) -> str:
    plural_name = plural(class_name)
    file_stem = kebab(class_name)
    return f"""
import {{ Module }} from '@nestjs/common';
import {{ TypeOrmModule }} from '@nestjs/typeorm';
import {{ LoggerModule }} from '../../common/logger/logger.module';
import {{ {class_name} }} from './{file_stem}.entity';
import {{ {plural_name}Repository }} from './{module_name}.repository';
import {{ {plural_name}Service }} from './{module_name}.service';
import {{ {plural_name}Controller }} from './{module_name}.controller';

@Module({{
  imports: [TypeOrmModule.forFeature([{class_name}]), LoggerModule],
  providers: [{plural_name}Repository, {plural_name}Service],
  controllers: [{plural_name}Controller],
  exports: [{plural_name}Service],
}})
export class {plural_name}Module {{}}
"""


def migration(number, table, fields) -> str:
    columns = ",\n".join(f"  {c} {sql}" + (" NOT NULL DEFAULT false" if sql == "boolean" else " NOT NULL")
                         for c, _t, sql, _v in fields)
    foreign_keys = "".join(f",\n  FOREIGN KEY ({c}) REFERENCES {plural(c[:-3])}(id)"
                           for c, *_x in fields if c.endswith("_id"))
    return f"""
CREATE TABLE {table} (
  id serial PRIMARY KEY,
{columns},
  created_at timestamp NOT NULL DEFAULT now(),
  updated_at timestamp NOT NULL DEFAULT now(){foreign_keys}
);
"""


def api(root: str) -> None:
    write_file(root, "package.json", json.dumps({
        "name": "bench-api", "description": "Shop API: orders, payments, invoices and shipments",
        "private": True, "scripts": {"build": "tsc -p tsconfig.json", "typecheck": "tsc --noEmit -p tsconfig.json"},
        "dependencies": {"@nestjs/common": "10.4.15", "@nestjs/core": "10.4.15", "@nestjs/event-emitter": "2.1.1",
                         "@nestjs/typeorm": "10.0.2", "typeorm": "0.3.20", "class-validator": "0.14.1",
                         "class-transformer": "0.5.1", "reflect-metadata": "0.2.2", "rxjs": "7.8.1"},
        "devDependencies": {"typescript": "5.6.3", "@types/node": "22.10.2"}}, indent=2) + "\n")
    write_file(root, "tsconfig.json", json.dumps({"compilerOptions": {
        "target": "ES2021", "module": "commonjs", "experimentalDecorators": True, "emitDecoratorMetadata": True,
        "strict": True, "strictPropertyInitialization": False, "skipLibCheck": True, "outDir": "dist",
        "baseUrl": "."}, "include": ["src"]}, indent=2) + "\n")
    write_file(root, ".gitignore", "node_modules/\ndist/\n")
    write_file(root, "src/common/logger/app-logger.ts", """
import { Injectable } from '@nestjs/common';

@Injectable()
export class AppLogger {
  info(message: string): void {
    process.stdout.write(`[info] ${message}\\n`);
  }

  error(message: string, cause?: unknown): void {
    process.stderr.write(`[error] ${message} ${cause ?? ''}\\n`);
  }
}
""")
    write_file(root, "src/common/logger/logger.module.ts", """
import { Module } from '@nestjs/common';
import { AppLogger } from './app-logger';

@Module({ providers: [AppLogger], exports: [AppLogger] })
export class LoggerModule {}
""")
    imports, module_names = [], []
    for i, (module_name, class_name, table, route, fields) in enumerate(MODULES, 1):
        file_stem = kebab(class_name)
        base = f"src/modules/{module_name}"
        write_file(root, f"{base}/{file_stem}.entity.ts", entity(module_name, class_name, table, fields))
        write_file(root, f"{base}/dto/create-{file_stem}.dto.ts", dto(class_name, fields, f"Create{class_name}Dto", False))
        write_file(root, f"{base}/dto/update-{file_stem}.dto.ts", dto(class_name, fields, f"Update{class_name}Dto", True))
        write_file(root, f"{base}/{module_name}.repository.ts", repository(module_name, class_name, table))
        write_file(root, f"{base}/{module_name}.service.ts", service(module_name, class_name))
        write_file(root, f"{base}/{module_name}.controller.ts", controller(module_name, class_name, route))
        write_file(root, f"{base}/{module_name}.module.ts", module(module_name, class_name))
        write_file(root, f"migrations/{i:03d}_create_{table}.sql", migration(i, table, fields))
        plural_name = plural(class_name)
        imports.append(f"import {{ {plural_name}Module }} from './modules/{module_name}/{module_name}.module';")
        module_names.append(f"{plural_name}Module")
    write_file(root, "src/app.module.ts", "import { Module } from '@nestjs/common';\n"
      "import { EventEmitterModule } from '@nestjs/event-emitter';\nimport { TypeOrmModule } from '@nestjs/typeorm';\n"
      + "\n".join(imports) + "\n\n@Module({\n  imports: [\n    TypeOrmModule.forRoot({ type: 'postgres', autoLoadEntities: true }),\n"
      "    EventEmitterModule.forRoot(),\n    " + ",\n    ".join(module_names) + ",\n  ],\n})\nexport class AppModule {}\n")
    write_file(root, "src/main.ts", """
import 'reflect-metadata';
import { ValidationPipe } from '@nestjs/common';
import { NestFactory } from '@nestjs/core';
import { AppModule } from './app.module';

async function bootstrap(): Promise<void> {
  const app = await NestFactory.create(AppModule);
  app.useGlobalPipes(new ValidationPipe({ whitelist: true }));
  await app.listen(3000);
}

void bootstrap();
""")
    write_file(root, "docs/business-rules.md", """
# Shop business rules

## Orders
- An order starts as `pending` and becomes `paid` when its payment is approved.
- A `shipped` order cannot be cancelled.
- Paying an order emits `order.paid`: its invoice is created and its shipment is prepared.

## Invoices
- Invoice numbers follow `F-<year>-<order id>` and are never reused.
- A voided invoice is not deleted: it is marked `is_voided`.

## Frequent customers
- A customer is frequent when they have 5 or more paid orders.

## Refunds
- Only approved payments can be refunded. A full refund returns the entire payment amount.
""")


def web(root: str) -> None:
    write_file(root, "package.json", json.dumps({"name": "bench-web", "description": "Shop web panel", "private": True,
                                                "dependencies": {"vue": "3.5.13", "vue-router": "4.5.0"}}, indent=2) + "\n")
    write_file(root, ".gitignore", "node_modules/\ndist/\n")
    write_file(root, "src/api/http-client.ts", """
export const API_URL = import.meta.env.VITE_API_URL ?? 'http://localhost:3000';

export async function fetchJson<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  if (!response.ok) throw new Error(`Error ${response.status} at ${path}`);
  return (await response.json()) as T;
}
""")
    routes = []
    for module_name, class_name, _t, route, fields in MODULES:
        plural_name = plural(class_name)
        properties = "\n".join(f"  {camel(c)}: {t};" for c, t, *_x in fields)
        write_file(root, f"src/api/{module_name}.ts", f"""
import {{ fetchJson }} from './http-client';

export interface {class_name} {{
  id: number;
{properties}
  createdAt: string;
}}

export function list{plural_name}(): Promise<{class_name}[]> {{
  return fetchJson<{class_name}[]>('/{route}');
}}

export function get{class_name}(id: number): Promise<{class_name}> {{
  return fetchJson<{class_name}>(`/{route}/${{id}}`);
}}

export function delete{class_name}(id: number): Promise<void> {{
  return fetchJson<void>(`/{route}/${{id}}`, {{ method: 'DELETE' }});
}}
""")
        write_file(root, f"src/views/{module_name}/{class_name}List.vue", f"""
<script setup lang="ts">
import {{ onMounted, ref }} from 'vue';
import {{ list{plural_name}, type {class_name} }} from '../../api/{module_name}';

const items = ref<{class_name}[]>([]);
const loading = ref(true);

onMounted(async () => {{
  items.value = await list{plural_name}();
  loading.value = false;
}});
</script>

<template>
  <section>
    <h1>{plural_name}</h1>
    <p v-if="loading">Loading…</p>
    <ul v-else>
      <li v-for="item in items" :key="item.id">
        <RouterLink :to="`/{route}/${{item.id}}`">#{{{{ item.id }}}}</RouterLink>
      </li>
    </ul>
  </section>
</template>
""")
        write_file(root, f"src/views/{module_name}/{class_name}Detail.vue", f"""
<script setup lang="ts">
import {{ onMounted, ref }} from 'vue';
import {{ useRoute }} from 'vue-router';
import {{ get{class_name}, type {class_name} }} from '../../api/{module_name}';

const route = useRoute();
const item = ref<{class_name} | null>(null);

onMounted(async () => {{
  item.value = await get{class_name}(Number(route.params.id));
}});
</script>

<template>
  <article v-if="item">
    <h1>{class_name} #{{{{ item.id }}}}</h1>
    <pre>{{{{ item }}}}</pre>
  </article>
</template>
""")
        routes.append(f"  {{ path: '/{route}', component: () => import('./views/{module_name}/{class_name}List.vue') }},\n"
                      f"  {{ path: '/{route}/:id', component: () => import('./views/{module_name}/{class_name}Detail.vue') }},")
    write_file(root, "src/router.ts", "import { createRouter, createWebHistory } from 'vue-router';\n\n"
      "export const router = createRouter({\n  history: createWebHistory(),\n  routes: [\n"
      + "\n".join(routes) + "\n  ],\n});\n")


def git_init(root: str) -> None:
    def git(*args):
        subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "user.email=bench@example.com", "-c", "user.name=bench", *args],
                       cwd=root, check=True, capture_output=True)
    git("init", "-q", "-b", "main")
    git("add", "-A")
    git("commit", "-q", "-m", "Initial shop: orders, payments, invoices, shipments and web panel")


def main() -> int:
    destination = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "bench-projects")
    for name, generator in (("bench-api", api), ("bench-web", web)):
        root = os.path.join(destination, name)
        if os.path.exists(root):
            print(f"{root} already exists: not touched")
            continue
        generator(root)
        git_init(root)
        count = sum(len(files) for directory, _s, files in os.walk(root) if ".git" not in directory)
        print(f"✅ {root} ({count} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
