import { ChefHat, CheckCheck, Flame, LoaderCircle, RefreshCw } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardFooter, CardHeader } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { useAvanzarPedido, usePendientesCocina, type EstadoCocina, type OrdenCocina } from '@/features/cocina/api'
import { useNow } from '@/hooks/use-now'
import { tiempoTranscurrido } from '@/lib/format'
import { cn } from '@/lib/utils'

/** Minutos de espera para avisar con color */
const AVISO_MIN = 15
const URGENTE_MIN = 25

function PedidoCard({ orden, ahora }: { orden: OrdenCocina; ahora: number }) {
  const avanzar = useAvanzarPedido()
  const minutos = (ahora - new Date(orden.creada).getTime()) / 60_000
  const nuevos = orden.items.filter((i) => i.estado === 'nuevo').length
  const preparando = orden.items.filter((i) => i.estado === 'en_preparacion').length
  const listos = orden.items.length - nuevos - preparando
  // La mesa ya tenía productos y pidió otra ronda: solo lo nuevo importa
  const otraRonda = nuevos > 0 && (preparando > 0 || listos > 0)

  function mutar(estado: EstadoCocina, mensaje: string) {
    avanzar.mutate({ id: orden.id, estado }, { onSuccess: () => toast.success(mensaje), onError: (err) => toast.error(err.message) })
  }

  return (
    <Card
      className={cn(
        'gap-3',
        minutos >= URGENTE_MIN ? 'border-destructive/60' : minutos >= AVISO_MIN ? 'border-warning/50' : undefined,
      )}
    >
      <CardHeader className="flex flex-row items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="truncate font-display text-3xl tracking-wide">{orden.referencia}</h3>
          <p className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
            #{orden.id}
            {otraRonda && (
              <span className="rounded-full bg-primary/15 px-2 py-0.5 text-xs font-semibold text-primary">
                +{nuevos} nuevo{nuevos === 1 ? '' : 's'}
              </span>
            )}
          </p>
        </div>
        <span
          className={cn(
            'shrink-0 rounded-full px-2.5 py-1 text-sm font-medium tabular-nums',
            minutos >= URGENTE_MIN
              ? 'bg-destructive/15 text-destructive'
              : minutos >= AVISO_MIN
                ? 'bg-warning/15 text-warning'
                : 'bg-secondary text-muted-foreground',
          )}
        >
          {tiempoTranscurrido(orden.creada, ahora)}
        </span>
      </CardHeader>
      <CardContent>
        {orden.items.length === 0 ? (
          <p className="text-muted-foreground italic">Sin productos todavía</p>
        ) : (
          <ul className="flex flex-col gap-2">
            {orden.items.map((item, i) => {
              const listo = item.estado === 'listo'
              return (
                <li key={i} className={cn('text-lg leading-snug', listo && 'text-muted-foreground line-through decoration-muted-foreground/50')}>
                  <span className={cn('mr-2 font-display text-2xl tabular-nums', !listo && 'text-primary')}>{item.cantidad}×</span>
                  <span className="font-medium">{item.producto}</span>
                  {item.estado === 'nuevo' && otraRonda && (
                    <span className="ml-2 rounded bg-primary px-1.5 py-0.5 align-middle text-xs font-semibold tracking-wide text-primary-foreground uppercase">
                      Nuevo
                    </span>
                  )}
                  {item.notas && !listo && (
                    <p className="mt-0.5 rounded-md bg-warning/10 px-2 py-1 text-base text-warning">⚠ {item.notas}</p>
                  )}
                </li>
              )
            })}
          </ul>
        )}
      </CardContent>
      <CardFooter className="flex flex-col gap-2">
        {nuevos > 0 && (
          <Button
            size="lg"
            className="h-14 w-full text-base"
            disabled={avanzar.isPending}
            onClick={() => mutar('en_proceso', `${orden.referencia}: en preparación`)}
          >
            {avanzar.isPending ? <LoaderCircle className="animate-spin" /> : <Flame />}
            {otraRonda ? `Preparar ${nuevos} nuevo${nuevos === 1 ? '' : 's'}` : 'Empezar a preparar'}
          </Button>
        )}
        {preparando > 0 && (
          <Button
            size="lg"
            className="h-14 w-full bg-success text-base text-success-foreground hover:bg-success/90"
            disabled={avanzar.isPending}
            onClick={() => mutar('lista', `${orden.referencia}: ¡lista!`)}
          >
            {avanzar.isPending ? <LoaderCircle className="animate-spin" /> : <CheckCheck />}
            {nuevos > 0 ? `Listos los ${preparando} en preparación` : 'Marcar como lista'}
          </Button>
        )}
      </CardFooter>
    </Card>
  )
}

function Columna({ titulo, ordenes, ahora, vacio }: { titulo: string; ordenes: OrdenCocina[]; ahora: number; vacio: string }) {
  return (
    <section className="flex flex-col gap-4" aria-label={titulo}>
      <h2 className="flex items-center gap-2 text-sm font-medium tracking-widest text-muted-foreground uppercase">
        {titulo}
        <span className="rounded-full bg-secondary px-2 py-0.5 text-xs tabular-nums">{ordenes.length}</span>
      </h2>
      {ordenes.length === 0 ? (
        <p className="rounded-xl border border-dashed border-border p-8 text-center text-muted-foreground">{vacio}</p>
      ) : (
        ordenes.map((o) => <PedidoCard key={o.id} orden={o} ahora={ahora} />)
      )}
    </section>
  )
}

export function CocinaPage() {
  const ahora = useNow()
  const { data: pedidos, isPending, isError, refetch, isFetching } = usePendientesCocina()

  if (isPending) {
    return (
      <div className="grid gap-6 md:grid-cols-2">
        <Skeleton className="h-72 rounded-xl" />
        <Skeleton className="h-72 rounded-xl" />
      </div>
    )
  }

  if (isError) {
    return (
      <div className="flex flex-col items-center gap-3 py-16 text-center text-muted-foreground">
        No se pudieron cargar los pedidos.
        <Button variant="secondary" onClick={() => refetch()}>
          Reintentar
        </Button>
      </div>
    )
  }

  const nuevas = pedidos.filter((p) => p.estado === 'abierta')
  const enProceso = pedidos.filter((p) => p.estado === 'en_proceso')

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-6">
      <div className="flex items-center justify-between gap-3">
        <p className="flex items-center gap-2 text-muted-foreground">
          <ChefHat className="size-5 text-primary" aria-hidden />
          {pedidos.length === 0 ? 'Sin pedidos pendientes' : `${pedidos.length} pedido${pedidos.length === 1 ? '' : 's'} en cocina`}
        </p>
        <Button variant="ghost" size="sm" onClick={() => refetch()}>
          <RefreshCw className={isFetching ? 'animate-spin' : ''} /> Actualizar
        </Button>
      </div>
      <div className="grid items-start gap-6 md:grid-cols-2">
        <Columna titulo="Nuevos" ordenes={nuevas} ahora={ahora} vacio="No hay pedidos nuevos" />
        <Columna titulo="En preparación" ordenes={enProceso} ahora={ahora} vacio="Nada en preparación" />
      </div>
    </div>
  )
}
