import { Pencil } from 'lucide-react'
import { useState } from 'react'

import type { StockMovementKind } from '@/api/inventory'
import { parseInventoryMutationError } from '@/components/admin/inventory/inventory-mutation-error'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { useAuth } from '@/hooks/use-auth'
import { useUpdateStockMovementNoteMutation } from '@/hooks/use-inventory-query'
import { alert } from '@/lib/alert'

type Props = {
  kind: StockMovementKind
  movementId: number
  /** Nama bahan / varian, untuk judul dialog. */
  itemName: string
  note: string
}

/** Catatan mutasi; admin dan pimpinan dapat mengubahnya. */
export function StockMovementNote({ kind, movementId, itemName, note }: Props) {
  const { user } = useAuth()
  const canEdit = user?.role === 'ADMIN' || user?.role === 'LEADERSHIP'
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState('')
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const mutation = useUpdateStockMovementNoteMutation(kind)
  const pending = mutation.isPending
  const inputId = `movement-note-${kind}-${movementId}`

  function openEditor() {
    setDraft(note)
    setErrorMessage(null)
    setOpen(true)
  }

  async function handleSave() {
    setErrorMessage(null)
    try {
      await mutation.mutateAsync({ id: movementId, note: draft.trim() })
      setOpen(false)
      alert.success('Catatan disimpan')
    } catch (err) {
      setErrorMessage(parseInventoryMutationError(err))
    }
  }

  return (
    <div className="flex items-center gap-1">
      <p className="text-on-surface-variant min-w-0 truncate text-sm" title={note || undefined}>
        {note || '—'}
      </p>
      {canEdit ? (
        <Button
          type="button"
          variant="ghost"
          className="text-on-surface-variant hover:text-primary size-8 shrink-0 p-0"
          onClick={openEditor}
          aria-label={`Ubah catatan ${itemName}`}
          title="Ubah catatan"
        >
          <Pencil className="size-3.5" />
        </Button>
      ) : null}

      <Dialog open={open} onOpenChange={(next) => !pending && setOpen(next)}>
        <DialogContent className="border-outline-variant bg-card sm:max-w-md" showCloseButton>
          <form
            className="grid gap-4"
            onSubmit={(e) => {
              e.preventDefault()
              void handleSave()
            }}
          >
            <DialogHeader>
              <DialogTitle>Ubah catatan mutasi</DialogTitle>
              <DialogDescription>
                {itemName}. Jumlah stok tidak berubah.
              </DialogDescription>
            </DialogHeader>
            <textarea
              id={inputId}
              aria-label="Catatan"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              disabled={pending}
              rows={4}
              className="border-outline-variant bg-field focus-visible:border-ring focus-visible:ring-ring/30 min-h-[88px] w-full rounded-lg border px-3 py-2 text-sm uppercase outline-none focus-visible:ring-[3px] disabled:opacity-50"
            />
            {errorMessage ? <p className="text-destructive text-sm">{errorMessage}</p> : null}
            <DialogFooter className="gap-2">
              <Button type="button" variant="outline" onClick={() => setOpen(false)} disabled={pending}>
                Batal
              </Button>
              <Button type="submit" disabled={pending || draft.trim() === note.trim()}>
                {pending ? 'Menyimpan…' : 'Simpan'}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  )
}
